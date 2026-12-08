#!/bin/sh
# SessionStart hook: warn if an agent-settings symlink has gone bad (replaced,
# dangling, or repointed). Repair is deliberately not attempted here -- see
# install.sh. Always exits 0.
set -eu

_check_emit() {
  _as_session_start_warning "$1" \
    "${2-the working agreement in CLAUDE.md or GEMINI.md may not be loaded in this session. }"
}

# settings.json is merged into ~/.claude by install.sh, which records a checksum of
# the repo file; a mismatch (or no record) means the repo changed since the last install.
_check_settings_fresh() {
  _check_settings_stamp="$HOME/.claude/.agent-settings-settings.cksum"
  [ -r "$REPO_DIR/dot-claude/settings.json" ] &&
    [ -f "$_check_settings_stamp" ] &&
    [ "$(cksum <"$REPO_DIR/dot-claude/settings.json")" = "$(cat "$_check_settings_stamp")" ]
}

# shellcheck disable=SC2329 # called by _as_each_table_row
_check_collect_broken_link() {
  if ! _as_link_ok "$REPO_DIR" "$HOME" "$1" "$2"; then
    printf ' %s' "$(_as_link_dest "$HOME" "$2")"
  fi
}

_check_broken_links() {
  _as_each_table_row "$REPO_DIR/links" _check_collect_broken_link
}

# shellcheck disable=SC2329 # called by _as_each_table_row
_check_flag_stale_build() {
  if ! _as_build_matches "$REPO_DIR" "$1" "$REPO_DIR/$2" 2>/dev/null; then
    printf '1'
  fi
}

_check_builds_stale() {
  _cbs_flags=$(_as_each_table_row "$REPO_DIR/harnesses" _check_flag_stale_build)
  [ -n "$_cbs_flags" ]
}

_check_validate_tables() {
  for _cvt_table in links harnesses; do
    _cvt_file="$REPO_DIR/$_cvt_table"
    if [ ! -r "$_cvt_file" ]; then
      _check_emit "agent-settings $_cvt_table table is missing or unreadable at $_cvt_file -- run install.sh."
      exit 0
    fi
    if ! _as_each_table_row "$_cvt_file" : 2>/dev/null; then
      _check_emit "agent-settings $_cvt_table table has a row without a destination at $_cvt_file."
      exit 0
    fi
  done
}

_check_broken_message() {
  _cbm_broken=$(_check_broken_links)
  if [ -n "$_cbm_broken" ]; then
    printf 'agent-settings symlinks are broken:%s -- run %s/install.sh and restart.' "$_cbm_broken" "$REPO_DIR"
  fi
}

_check_stale_message() {
  if _check_builds_stale; then
    printf 'agent-settings build artifacts are stale -- run %s/install.sh.' "$REPO_DIR"
  fi
}

_check_settings_message() {
  if ! _check_settings_fresh; then
    printf 'agent-settings settings.json is out of date in ~/.claude -- run %s/install.sh.' "$REPO_DIR"
  fi
}

_check_join() {
  _cj_joined=""
  for _cj_part in "$@"; do
    [ -z "$_cj_part" ] || _cj_joined="${_cj_joined:+$_cj_joined }$_cj_part"
  done
  printf '%s' "$_cj_joined"
}

_check_report() {
  _cr_broken=$(_check_broken_message)
  _cr_stale=$(_check_stale_message)
  _cr_settings=$(_check_settings_message)
  _cr_messages=$(_check_join "$_cr_broken" "$_cr_stale" "$_cr_settings")
  [ -n "$_cr_messages" ] || return 0
  if [ -n "$_cr_broken$_cr_stale" ]; then
    _check_emit "$_cr_messages"
  else
    _check_emit "$_cr_messages" ""
  fi
}

main() {
  _main_dir=$(cd -P -- "$(dirname "$0")" && pwd -P)
  REPO_DIR=$(cd -P -- "$_main_dir/../.." && pwd -P)
  readonly REPO_DIR
  # shellcheck source=bin/lib/common.sh
  . "$REPO_DIR/bin/lib/common.sh"

  _check_validate_tables
  _check_report
  exit 0
}

main "$@"
