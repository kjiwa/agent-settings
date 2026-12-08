#!/bin/sh
# PostModelSwitch and ConfigChange hook: puts the repository's model back in
# ~/.claude/settings.json when something saved another, so a model pick lasts only for its
# session. The session that picked keeps its model: Claude Code reads the key once at start.
# Prints nothing to stdout (PostModelSwitch hands stdout to Claude as context) and never
# exits 2 (on ConfigChange that blocks the settings reload).
set -eu

readonly SETTINGS_FILE="$HOME/.claude/settings.json"
readonly LOCK_FILE="$HOME/.claude/pin-model.lock"
# Set once this run holds LOCK_FILE.
LOCK_HELD=""

# EXIT trap. Every failure exits 1, whatever status jq or a signal left.
_pin_on_exit() {
  _poe_rc=$?
  rm -f "$SETTINGS_FILE.tmp.$$"
  [ -z "$LOCK_HELD" ] || _as_unlock "$LOCK_FILE"
  if [ "$_poe_rc" -ne 0 ]; then
    echo "pin-model: could not put the model back in $SETTINGS_FILE" >&2
    exit 1
  fi
}

_pin_require_jq() {
  if ! command -v jq >/dev/null 2>&1; then
    echo "pin-model: jq is required but not installed" >&2
    exit 1
  fi
}

# One run at a time rewrites the file. Every open session starts one for the same change, and
# a run that finds the lock held leaves the work to its holder.
_pin_lock() {
  _pl_rc=0
  _as_lock "$LOCK_FILE" || _pl_rc=$?
  case "$_pl_rc" in
    0) LOCK_HELD=1 ;;
    1) exit 0 ;;
    *) exit 1 ;;
  esac
}

# Sets the model of SETTINGS_FILE to $1 unless it already is.
_pin_restore() {
  _as_validate_json_object "$SETTINGS_FILE" "settings.json"
  _pr_have=$(jq -r '.model // empty' "$SETTINGS_FILE")
  [ "$_pr_have" != "$1" ] || return 0
  # shellcheck disable=SC2016 # $model is a jq --arg variable, not shell expansion
  _as_merge_json "$SETTINGS_FILE" "settings.json" --arg model "$1" '.model = $model'
}

main() {
  trap '_pin_on_exit' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"

  _pin_require_jq
  [ -s "$SETTINGS_FILE" ] || exit 0
  _main_want=$(jq -r '.model // empty' "$_main_repo/dot-claude/settings.json")
  [ -n "$_main_want" ] || exit 0
  _pin_lock
  _pin_restore "$_main_want"
}

main "$@"
