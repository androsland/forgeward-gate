#!/usr/bin/env bash
# forgeward-install-pre-push.sh [repo-path]
#
# Turn on forgeward's pre-push enforcement for a repo:
#   1. mark the repo opted-in            (git config forgeward.gate enabled)
#   2. install a pre-push hook into the repo's EFFECTIVE hooks dir — the one git
#      actually uses, i.e. honoring core.hooksPath. If core.hooksPath points at a
#      shared/global dir, the hook lives there and runs for every repo, but the
#      enforcer is opt-in (step 1) so it is a NO-OP everywhere except repos that ran
#      this installer. That is why the opt-in exists.
#
# Idempotent. Refuses to clobber a foreign pre-push — prints how to chain instead.
# gstack's managed wrapper is the one recognized exception: it deliberately chains
# `pre-push.local` in the effective hooks dir, so forgeward installs there without
# modifying gstack.
#
# Husky v9 is the second exception. Its effective pre-push is a generated stub in the
# gitignored `.husky/_/` that sources `h`, and `h` sources the user's PER-USER
# `${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh` before it runs the repo's tracked
# `.husky/pre-push`. The installer detects the stub by content and writes one delimited
# block into that init file, never into the repo, so no machine-specific path is committed.
set -euo pipefail

# Locale-pinned repo-wide, not per-effect — see CLAUDE.md. A non-interactive script
# must not have its behaviour depend on the invoker's environment: character classes,
# collation and grep's handling of invalid UTF-8 all move with the locale, and the
# last one was a complete bypass of an ambiguity guard before it was pinned.
export LC_ALL=C
repo="${1:-$(pwd)}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
enforcer="$here/forgeward-pre-push.sh"
marker_line="# forgeward-pre-push enforcement"
gstack_marker="# gstack-redact pre-push (managed)"

[ -x "$enforcer" ] || { echo "error: enforcer not found/executable: $enforcer" >&2; exit 1; }
git -C "$repo" rev-parse --git-dir >/dev/null 2>&1 || { echo "error: not a git repo: $repo" >&2; exit 1; }

# resolve the EFFECTIVE pre-push path (respects core.hooksPath)
hook="$(git -C "$repo" rev-parse --path-format=absolute --git-path hooks/pre-push 2>/dev/null || true)"
if [ -z "$hook" ]; then
  hook="$(git -C "$repo" rev-parse --git-path hooks/pre-push)"
  case "$hook" in /*) ;; *) hook="$(cd "$repo" && cd "$(dirname "$hook")" && pwd)/pre-push" ;; esac
fi
mkdir -p "$(dirname "$hook")"

hooks_path_cfg="$(git -C "$repo" config --get core.hooksPath || true)"

husky_begin="# >>> forgeward pre-push enforcement >>>"
husky_end="# <<< forgeward pre-push enforcement <<<"
husky_stub=$'#!/usr/bin/env sh\n. "$(dirname "$0")/h"'

# Husky v9 is recognised by what the file IS, not by core.hooksPath: the stub is exactly
# these 39 bytes, with or without one trailing LF, and `h` sits beside it.
is_husky=0
if [ -f "$hook" ] && [ -f "$(dirname "$hook")/h" ]; then
  stub_size="$(wc -c < "$hook" | tr -d ' ')"
  if { [ "$stub_size" = 39 ] || [ "$stub_size" = 40 ]; } && [ "$(cat "$hook")" = "$husky_stub" ]; then
    is_husky=1
  fi
fi

# POSIX sh, because Husky's h is `#!/usr/bin/env sh` and sources this text into itself.
emit_husky_block() {
  local q
  q="${enforcer//\'/\'\\\'\'}"
  cat <<'BLOCK_HEAD'
# >>> forgeward pre-push enforcement >>>
# Written by forgeward-install-pre-push.sh; a re-install replaces it.
# Husky sources this file for every hook in every Husky v9 repo of this user, so this
# acts only on pre-push in repos where forgeward.gate is enabled.
# Delete the lines between the markers to remove it.
if [ "${n-}" = "pre-push" ] && [ "$(git config --get forgeward.gate 2>/dev/null)" = "enabled" ]; then
BLOCK_HEAD
  printf "  _forgeward_enforcer='%s'\n" "$q"
  cat <<'BLOCK_TAIL'
  if [ ! -x "$_forgeward_enforcer" ]; then
    echo "forgeward pre-push: enforcer not found ($_forgeward_enforcer); re-run forgeward-install-pre-push.sh from your current forgeward plugin." >&2
    exit 1
  fi
  _forgeward_buf="$(mktemp "${TMPDIR:-/tmp}/forgeward-pre-push.XXXXXX")" || {
    echo "forgeward pre-push: could not create a temp file to buffer the push; refusing." >&2
    exit 1
  }
  if ! cat > "$_forgeward_buf"; then
    rm -f "$_forgeward_buf"
    echo "forgeward pre-push: could not buffer the push; refusing." >&2
    exit 1
  fi
  "$_forgeward_enforcer" "$@" < "$_forgeward_buf"
  _forgeward_rc=$?
  if [ "$_forgeward_rc" -ne 0 ]; then
    rm -f "$_forgeward_buf"
    exit "$_forgeward_rc"
  fi
  exec < "$_forgeward_buf"
  rm -f "$_forgeward_buf"
  unset _forgeward_enforcer _forgeward_buf _forgeward_rc
fi
# <<< forgeward pre-push enforcement <<<
BLOCK_TAIL
}

# Read a line at a time, keeping track of whether the last line had its LF.
# Sets `line` and `term` (1 = LF-terminated); returns 1 at end of input.
next_line() {
  if IFS= read -r line; then term=1; return 0; fi
  term=0
  [ -n "$line" ]
}

if [ "$is_husky" = 1 ]; then
  husky_h="$(dirname "$hook")/h"
  if ! grep -qF -- 'i="${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh"' "$husky_h" 2>/dev/null \
    || ! grep -qF -- '[ -f "$i" ] && . "$i"' "$husky_h" 2>/dev/null; then
    echo "This Husky version's h does not source init.sh, so forgeward cannot chain through it:" >&2
    echo "  $husky_h" >&2
    echo "Nothing was written (the repo was not opted in)." >&2
    exit 1
  fi
  # Mirrors h's own `s`: h exits before it sources init.sh when this file is absent.
  husky_repo_script="$(dirname "$(dirname "$hook")")/pre-push"
  if [ ! -f "$husky_repo_script" ]; then
    echo "This repo has no Husky pre-push script:" >&2
    echo "  $husky_repo_script" >&2
    echo "Husky sources init.sh only after it finds that file, so forgeward cannot enforce" >&2
    echo "through Husky here. Adding one is the repo's own (tracked) decision." >&2
    echo "Nothing was written (the repo was not opted in)." >&2
    exit 1
  fi

  init="${XDG_CONFIG_HOME:-$HOME/.config}/husky/init.sh"

  if [ -e "$init" ]; then
    depth=0; bad=0; line=""
    while next_line; do
      if [ "$line" = "$husky_begin" ]; then
        [ "$depth" = 0 ] || bad=1
        depth=1
      elif [ "$line" = "$husky_end" ]; then
        [ "$depth" = 1 ] || bad=1
        depth=0
      fi
    done < "$init"
    if [ "$bad" = 1 ] || [ "$depth" != 0 ]; then
      echo "Husky init file has unpaired or nested forgeward markers:" >&2
      echo "  $init" >&2
      echo "Left it untouched (the repo was not opted in). Fix or delete the marker lines, then re-run." >&2
      exit 1
    fi
  fi

  mkdir -p "$(dirname "$init")"
  # Rebuilt in a temp file beside it, then copied over the target with `cat >` rather than
  # `mv`: init.sh may be a symlink into a dotfiles repo, and `cat >` keeps the link and mode.
  init_tmp="$(mktemp "$(dirname "$init")/.init.sh.forgeward.XXXXXX")"
  trap 'rm -f "$init_tmp"' EXIT
  placed=0; skipping=0; last_open=0; line=""
  if [ -e "$init" ]; then
    while next_line; do
      if [ "$line" = "$husky_begin" ]; then
        skipping=1; last_open=0
        if [ "$placed" = 0 ]; then emit_husky_block >> "$init_tmp"; placed=1; fi
        continue
      fi
      if [ "$line" = "$husky_end" ]; then skipping=0; last_open=0; continue; fi
      [ "$skipping" = 0 ] || continue
      if [ "$term" = 1 ]; then printf '%s\n' "$line" >> "$init_tmp"; last_open=0
      else printf '%s' "$line" >> "$init_tmp"; last_open=1; fi
    done < "$init"
  fi
  if [ "$placed" = 0 ]; then
    [ "$last_open" = 0 ] || printf '\n' >> "$init_tmp"
    emit_husky_block >> "$init_tmp"
  fi
  cat "$init_tmp" > "$init"
  rm -f "$init_tmp"
  trap - EXIT

  # Opt in only AFTER the block is in place, as on the plain path.
  git -C "$repo" config forgeward.gate enabled

  echo "forgeward: pre-push enforcement enabled through Husky."
  echo "  opt-in:   git config forgeward.gate = enabled  (in $repo)"
  echo "  hook:     $init"
  echo "            Husky's PER-USER init file, sourced before every Husky v9 hook in every"
  echo "            repo of this user; the block acts only on pre-push where forgeward.gate"
  echo "            is enabled."
  echo "  enforcer: $enforcer"
  echo "  chained:  the repo's .husky/pre-push runs after forgeward passes, with the same stdin"
  echo
  echo "  Husky-specific limits:"
  echo "    - HUSKY=0 does NOT disable it: init.sh is sourced before Husky checks HUSKY."
  echo "    - one block serves all of this user's Husky repos, so the most recent install's"
  echo "      enforcer path applies to all of them."
  echo "    - a worktree where 'npm install' never ran has no .husky/_ and runs no hooks."
  echo "    - the repo must keep a .husky/pre-push; Husky skips init.sh without it."
  echo "    - 'git push --no-verify' skips it."
  echo "    - re-run this installer in a fresh clone (the opt-in is per repo) and after a"
  echo "      forgeward plugin update (the enforcer path is baked into the block)."
  echo
  echo "  Honest limits — strong, not indestructible:"
  echo "    - the marker is a local file; it can be forged by anyone with repo access."
  echo "    - the credential scan needs Gitleaks; without it the hook warns and keeps only"
  echo "      marker enforcement active. FORGEWARD_SECRET_SCAN=skip bypasses that scan"
  echo "      visibly and logs a value-free event under the repository's common git dir."
  echo "  For an unbypassable boundary, gate the MERGE server-side with /forgeward:ci-gate."
  exit 0
fi

target="$hook"
if [ -f "$hook" ] && grep -qF "$gstack_marker" "$hook" 2>/dev/null; then
  target="$(dirname "$hook")/pre-push.local"
fi

if [ -e "$target" ] && ! grep -qF "$marker_line" "$target" 2>/dev/null; then
  echo "A pre-push hook already exists and is not forgeward's:" >&2
  echo "  $target" >&2
  echo "Left it untouched (the repo was not opted in)." >&2
  if git -C "$repo" ls-files --error-unmatch -- "$target" >/dev/null 2>&1; then
    echo "It is tracked by the repo, so adding the enforcer's machine-specific path there would" >&2
    echo "commit that path to every clone." >&2
  else
    echo "To chain forgeward, add inside that hook:" >&2
    echo "  \"$enforcer\" \"\$@\" || exit 1" >&2
    echo "A hook manager (Husky v4, lefthook, simple-git-hooks, pre-commit) may regenerate that file" >&2
    echo "and drop the line; it does not belong in the manager's config, which is usually tracked." >&2
  fi
  exit 1
fi

cat > "$target" <<HOOK
#!/usr/bin/env bash
$marker_line — gates every pushed ref against its /forgeward:gate marker.
# Enforces only in repos with 'git config forgeward.gate enabled'. Bypass: --no-verify
exec "$enforcer" "\$@"
HOOK
chmod +x "$target"

# Opt in only AFTER the hook is in place, so a refused/failed install never leaves a
# repo flagged as gated without a working hook.
git -C "$repo" config forgeward.gate enabled

echo "forgeward: pre-push enforcement enabled for this repo."
echo "  opt-in:   git config forgeward.gate = enabled  (in $repo)"
echo "  hook:     $target"
echo "  enforcer: $enforcer"
if [ "$target" != "$hook" ]; then
  echo "  chained:  gstack's managed pre-push runs this pre-push.local first"
fi
if [ -n "$hooks_path_cfg" ]; then
  echo "  NOTE: core.hooksPath is set ($hooks_path_cfg), so this hook is SHARED across"
  echo "        your repos — but it enforces ONLY where forgeward.gate is enabled, so"
  echo "        other repos are unaffected."
fi
echo
echo "  Honest limits — strong, not indestructible:"
echo "    - 'git push --no-verify' skips it (a deliberate, visible opt-out)."
echo "    - the marker is a local file; it can be forged by anyone with repo access."
echo "    - git hooks are not cloned; re-run this installer in a fresh clone, and after"
echo "      a forgeward plugin update (the enforcer path is baked into the hook above)."
echo "    - the credential scan needs Gitleaks; without it the hook warns and keeps only"
echo "      marker enforcement active. FORGEWARD_SECRET_SCAN=skip bypasses that scan"
echo "      visibly and logs a value-free event under the repository's common git dir."
echo "  For an unbypassable boundary, gate the MERGE server-side with /forgeward:ci-gate."
