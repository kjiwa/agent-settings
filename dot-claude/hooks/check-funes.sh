#!/bin/sh
# SessionStart hook: surface what `funes status` reported at the previous session start about
# a stale integration, a newer release, an unreachable or unauthorized remote memory, or pending
# rows holding secrets. Reads a cache and refreshes it in the background, so it never waits on funes.
# Always exits 0, silent when funes is healthy or the cache is missing.
set -eu

readonly FUNES_BIN="$HOME/.local/bin/funes"
readonly STATUS_CACHE="$HOME/.claude/funes-status.txt"
readonly LOCK_FILE="$HOME/.claude/funes-status.lock"

_check_funes_warnings() {
  while IFS= read -r _cfw_line || [ -n "$_cfw_line" ]; do
    case "$_cfw_line" in
      "note: "* | "update available: "* | "not authorized to read "*) printf '%s\n' "$_cfw_line" ;;
      unreachable) printf '%s\n' "remote memory unreachable; recall falls back to local memory" ;;
      *"hold secrets"*) printf '%s\n' "${_cfw_line#"${_cfw_line%%[![:space:]]*}"}" ;;
    esac
  done
}

# One refresh at a time, so a funes that hangs does not gain a process at each session start.
_refresh_status_cache() {
  _as_lock "$LOCK_FILE" || return 0
  _rsc_tmp="$STATUS_CACHE.tmp.$$"
  trap 'rm -f "$_rsc_tmp"; _as_unlock "$LOCK_FILE"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  "$FUNES_BIN" status >"$_rsc_tmp" 2>&1 || true
  mv "$_rsc_tmp" "$STATUS_CACHE"
}

_check_funes_start_refresh() {
  mkdir -p "$(dirname "$STATUS_CACHE")"
  nohup "$1" --refresh </dev/null >/dev/null 2>&1 &
}

_check_funes_report() {
  [ -f "$STATUS_CACHE" ] || return 0
  _cfr_warnings=$(_check_funes_warnings <"$STATUS_CACHE" || true)
  [ -n "$_cfr_warnings" ] || return 0
  _as_session_start_warning "funes: $_cfr_warnings" "" || true
}

main() {
  if [ ! -x "$FUNES_BIN" ]; then
    exit 0
  fi
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  if [ "${1:-}" = "--refresh" ]; then
    _refresh_status_cache
    exit 0
  fi
  _check_funes_start_refresh "$0"
  _check_funes_report
  exit 0
}

main "$@"
