#!/bin/sh
# Stop, StopFailure and SessionEnd hook: append the cached quota utilization and
# extra-usage spend from ~/.claude.json to ~/.claude/quota-log.jsonl, which
# bin/usage-report.py reads. Appends nothing when the cache is absent or already
# logged.
set -eu

_quota_last_fetched_ms() {
  _qlf_log="$1"
  [ -r "$_qlf_log" ] || return 0
  # A truncated last line must not stop later appends.
  tail -n 1 "$_qlf_log" | jq -r '.fetchedAtMs' 2>/dev/null || :
}

_quota_end_last_line() {
  _qel_log="$1"
  # $(...) drops a trailing newline, so output means the last line is unterminated.
  if [ -s "$_qel_log" ] && [ -n "$(tail -c 1 "$_qel_log")" ]; then
    echo >>"$_qel_log"
  fi
}

_quota_require_inputs() {
  command -v jq >/dev/null 2>&1 || exit 0
  [ -r "$HOME/.claude.json" ] || exit 0
}

_quota_append() {
  _qa_log="$HOME/.claude/quota-log.jsonl"
  mkdir -p "$HOME/.claude"
  _quota_end_last_line "$_qa_log"
  _qa_last=$(_quota_last_fetched_ms "$_qa_log")
  jq -c --arg last "$_qa_last" -f "$(dirname "$0")/quota.jq" "$HOME/.claude.json" >>"$_qa_log"
}

main() {
  _quota_require_inputs
  _quota_append
}

main "$@"
