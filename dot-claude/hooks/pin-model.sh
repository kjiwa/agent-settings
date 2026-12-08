#!/bin/sh
# PostModelSwitch and ConfigChange hook: puts the repository's model back in
# ~/.claude/settings.json when something saved another, so a model pick lasts only for its
# session. The session that picked keeps its model: Claude Code reads the key once at start.
# Prints nothing to stdout (PostModelSwitch hands stdout to Claude as context) and never
# exits 2 (on ConfigChange that blocks the settings reload).
set -eu

_pin_cleanup() {
  rm -f "$HOME/.claude/settings.json.tmp.$$"
}

_pin_require_jq() {
  if ! command -v jq >/dev/null 2>&1; then
    echo "pin-model: jq is required but not installed" >&2
    exit 1
  fi
}

main() {
  _main_dir=$(cd -P -- "$(dirname "$0")" && pwd -P)
  REPO_DIR=$(cd -P -- "$_main_dir/../.." && pwd -P)
  readonly REPO_DIR
  # shellcheck source=bin/lib/common.sh
  . "$REPO_DIR/bin/lib/common.sh"

  _pin_require_jq
  _main_live="$HOME/.claude/settings.json"
  [ -e "$_main_live" ] || exit 0
  _main_want=$(jq -r '.model // empty' "$REPO_DIR/dot-claude/settings.json") || exit 1
  [ -n "$_main_want" ] || exit 0
  _as_validate_json_object "$_main_live" "settings.json"
  _main_have=$(jq -r '.model // empty' "$_main_live") || exit 1
  [ "$_main_have" != "$_main_want" ] || exit 0

  trap '_pin_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  # shellcheck disable=SC2016 # $model is a jq --arg variable, not shell expansion
  _as_merge_json "$_main_live" "settings.json" --arg model "$_main_want" '.model = $model'
}

main "$@"
