#!/bin/sh
# Claude Code runtime test: runs the real `claude` binary against the local mock
# API with a seeded $FAKE_HOME/.claude.json, asserting the request body carries
# this repo's config. Run via bin/harness/run.sh, which sets REPO_DIR, FAKE_HOME,
# CAPTURE_FILE, MOCK_PORT, and TIMEOUT_BIN. Skips (exit 0) if `claude` is not installed.
set -eu

_cc_seed_claude_json() {
  _ccs_home="$1"
  _ccs_key="$2"
  _ccs_last20=$(printf '%s' "$_ccs_key" | tail -c 20)
  python3 "$REPO_DIR/bin/harness/seed_claude_json.py" "$_ccs_home/.claude.json" "$_ccs_home" "$_ccs_last20"
}

_cc_run() {
  # Args after the prompt are extra claude flags.
  _ccr_prompt="$1"
  shift
  : >"$CAPTURE_FILE"
  _harness_run_timeout 60 env \
    HOME="$FAKE_HOME" \
    ANTHROPIC_API_KEY="$FAKE_KEY" \
    ANTHROPIC_BASE_URL="http://127.0.0.1:$MOCK_PORT" \
    "$CLAUDE_BIN" -p "$_ccr_prompt" --permission-mode plan "$@" >"$FAKE_HOME/.run.out" 2>&1 || {
      echo "claude invocation failed for prompt: $_ccr_prompt" >&2
      tail -n 20 "$FAKE_HOME/.run.out" >&2
      exit 1
    }
}

_cc_link_row() {
  # Prints "<target> <path>" for the links row whose path is $1.
  _ccl_row=$(awk -v p="$1" '$2 == p { print $1 " " $2 }' "$REPO_DIR/links")
  if [ -z "$_ccl_row" ]; then
    echo "no links entry for $1" >&2
    exit 1
  fi
  printf '%s\n' "$_ccl_row"
}

_cc_wait_for() {
  # Polls up to 10s for the command in "$@" to succeed.
  _ccw_message="$1"
  shift
  _ccw_tries=0
  until "$@" 2>/dev/null; do
    _ccw_tries=$((_ccw_tries + 1))
    if [ "$_ccw_tries" -gt 100 ]; then
      echo "$_ccw_message" >&2
      exit 1
    fi
    sleep 0.1
  done
}

_cc_scenario_base_turn() {
  echo "claude-code: base turn"
  _cc_run "ping"
  _harness_assert "ping" \
    "Working agreement" \
    "Execution handoff" \
    "Terraform/HCL" \
    "Playwright verification routine" \
    "posix-shell" \
    "already-approved plan file" \
    "IAM/CloudTrail forensics" \
    "Public-release code review" \
    "prior-plans" \
    "!symlinks are broken" \
    "!settings.json is out of date"
}

_cc_scenario_broken_link() {
  echo "claude-code: broken link surfaces the SessionStart warning"
  _ccsb_link=$(_cc_link_row ".claude/commands")
  _ccsb_target=${_ccsb_link% *}
  _ccsb_path=${_ccsb_link#* }
  rm -f "$FAKE_HOME/$_ccsb_path"
  ln -s /nonexistent-agent-settings-target "$FAKE_HOME/$_ccsb_path"
  _cc_run "ping"
  _harness_assert "ping" "symlinks are broken"
  rm -f "$FAKE_HOME/$_ccsb_path"
  ln -sfn "$REPO_DIR/$_ccsb_target" "$FAKE_HOME/$_ccsb_path"
}

_cc_scenario_stale_checksum() {
  echo "claude-code: stale settings checksum surfaces the SessionStart warning"
  _ccsc_stamp="$FAKE_HOME/.claude/.agent-settings-settings.cksum"
  cp "$_ccsc_stamp" "$_ccsc_stamp.keep"
  echo "0 0" >"$_ccsc_stamp"
  _cc_run "ping"
  _harness_assert "ping" "settings.json is out of date"
  mv "$_ccsc_stamp.keep" "$_ccsc_stamp"
}

_cc_scenario_funes_warning() {
  echo "claude-code: funes warning surfaces the SessionStart warning"
  mkdir -p "$FAKE_HOME/.local/bin"
  printf '#!/bin/sh\necho "update available: funes 9.9.9 (you have 1.0.0)"\n' >"$FAKE_HOME/.local/bin/funes"
  chmod +x "$FAKE_HOME/.local/bin/funes"
  rm -f "$FAKE_HOME/.claude/funes-status.txt"
  _cc_run "ping"
  _cc_wait_for "no funes-status.txt after the first SessionStart" \
    test -f "$FAKE_HOME/.claude/funes-status.txt"
  _cc_run "ping"
  _harness_assert "ping" "update available: funes 9.9.9"
  rm -f "$FAKE_HOME/.local/bin/funes" "$FAKE_HOME/.claude/funes-status.txt"
}

_cc_scenario_sync_skipped() {
  echo "claude-code: the settings sync skips the hermetic HOME"
  _ccss_log="$FAKE_HOME/.claude/settings-sync.log"
  _cc_wait_for "no sync-settings skip line in $_ccss_log" \
    grep -q 'sync-settings: note: skipped' "$_ccss_log"
  if grep -q 'sync-settings: pulled' "$_ccss_log"; then
    echo "the settings sync pulled inside the hermetic HOME:" >&2
    cat "$_ccss_log" >&2
    exit 1
  fi
}

_cc_scenario_slash_command() {
  echo "claude-code: slash command body reaches the request"
  _cc_run "/usage-audit"
  _harness_assert "/usage-audit" "CAPABILITIES.md"
}

_cc_scenario_doctor() {
  echo "claude-code: doctor exits 0 against the hermetic HOME"
  _harness_run_timeout 60 env HOME="$FAKE_HOME" "$CLAUDE_BIN" doctor </dev/null >"$FAKE_HOME/.run.out" 2>&1 || {
    echo "claude doctor failed against hermetic HOME" >&2
    tail -n 20 "$FAKE_HOME/.run.out" >&2
    exit 1
  }
}

_cc_scenario_model_pick_not_saved() {
  echo "claude-code: a saved model pick is put back"
  for _ccm_mode in pick edit; do
    _harness_run_timeout 60 python3 "$REPO_DIR/bin/harness/model_pick.py" "$_ccm_mode" \
      "$CLAUDE_BIN" "$FAKE_HOME" "http://127.0.0.1:$MOCK_PORT" "$FAKE_KEY" \
      "$REPO_DIR/dot-claude/settings.json" "$CAPTURE_FILE" || {
      echo "model_pick.py $_ccm_mode failed: a saved model pick was not put back" >&2
      exit 1
    }
  done
}

main() {
  # shellcheck source=bin/harness/common.sh
  . "$REPO_DIR/bin/harness/common.sh"

  CLAUDE_BIN=$(_harness_resolve_bin "${CLAUDE_BIN:-}" "claude")
  readonly CLAUDE_BIN
  if [ -z "$CLAUDE_BIN" ]; then
    echo "claude binary not found, skipping Claude Code harness test" >&2
    return 0
  fi

  FAKE_KEY="sk-ant-mock0000000000000000000000000000000000000000000000000000"
  readonly FAKE_KEY
  cd "$FAKE_HOME"
  _cc_seed_claude_json "$FAKE_HOME" "$FAKE_KEY"

  _cc_scenario_base_turn
  _cc_scenario_broken_link
  _cc_scenario_stale_checksum
  _cc_scenario_funes_warning
  _cc_scenario_sync_skipped
  _cc_scenario_slash_command
  _cc_scenario_doctor
  _cc_scenario_model_pick_not_saved

  echo "claude-code: all assertions passed"
}

main "$@"
