#!/bin/sh
# Shared POSIX helpers sourced by bin/harness/{claude_code,cline}.sh.

_harness_resolve_bin() {
  _hrb_override="$1"
  _hrb_name="$2"
  if [ -n "$_hrb_override" ]; then
    printf '%s\n' "$_hrb_override"
    return
  fi
  if [ -x "$REPO_DIR/node_modules/.bin/$_hrb_name" ]; then
    printf '%s\n' "$REPO_DIR/node_modules/.bin/$_hrb_name"
    return
  fi
  command -v "$_hrb_name" || true
}

_harness_run_timeout() {
  _hrt_secs="$1"
  shift
  if [ -n "${TIMEOUT_BIN:-}" ]; then
    "$TIMEOUT_BIN" "$_hrt_secs" "$@"
  else
    "$@"
  fi
}

_harness_assert() {
  _ha_prompt="$1"
  shift
  python3 "$REPO_DIR/bin/harness/assert_prompt.py" "$CAPTURE_FILE" "$_ha_prompt" "$@"
}
