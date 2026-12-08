#!/bin/sh
# SessionStart hook: warn when the last plans, config, or settings sync failed. Claude Code and
# Antigravity runs share the plans log, and the config and settings syncs share another. Always
# exits 0, silent unless a last outcome is an error.
set -eu

# The logs also hold git's own messages and "note: " lines, which report no outcome.
# Prints "<name> sync failed: <line> -- see <log>" if the last outcome of the sync tagged $1 in
# log $2 is an error.
_check_failure() {
  [ -r "$2" ] || return 0
  _cf_line=$(grep " $1: " "$2" | grep -v " $1: note: " | tail -n 1)
  case "$_cf_line" in
    *" $1: error: "*) printf '%s sync failed: %s -- see %s' "${1#sync-}" "$_cf_line" "$2" ;;
  esac
}

main() {
  _main_plans=$(_check_failure sync-plans "$HOME/.claude/plans-sync.log")
  _main_config=$(_check_failure sync-config "$HOME/.claude/settings-sync.log")
  _main_settings=$(_check_failure sync-settings "$HOME/.claude/settings-sync.log")
  _main_msg="$_main_plans${_main_plans:+${_main_config:+; }}$_main_config"
  _main_msg="$_main_msg${_main_msg:+${_main_settings:+; }}$_main_settings"
  if [ -z "$_main_msg" ]; then
    exit 0
  fi
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  _as_session_start_warning "$_main_msg" "" || true
  exit 0
}

main "$@"
