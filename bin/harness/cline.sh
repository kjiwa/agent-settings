#!/bin/sh
# Cline runtime test: runs the real `cline` binary against the local mock API with an
# openai-compatible provider configured via `cline auth` (not a hand-written
# providers.json -- that shape isn't documented and the CLI has a stable way to write
# it). Uses a plain HOME override rather than --data-dir/--config: cline then reads
# ~/.cline/skills and ~/.cline/data/settings exactly as this repo's `links` table
# points them, matching how the config is meant to land on a real machine. Run via
# bin/harness/run.sh, which sets REPO_DIR, FAKE_HOME, CAPTURE_FILE, MOCK_PORT, and
# TIMEOUT_BIN. Skips (exit 0) if `cline` is not installed.
set -eu

_cl_run() {
  _clr_prompt="$1"
  : >"$CAPTURE_FILE"
  # A prompt argument defaults to yolo mode, which never ends on the mock's text-only reply.
  _harness_run_timeout 60 env HOME="$FAKE_HOME" "$CLINE_BIN" "$_clr_prompt" \
    --act --json --provider openai-compatible --cwd "$FAKE_HOME" >"$FAKE_HOME/.run.out" 2>&1 || {
      echo "cline invocation failed for prompt: $_clr_prompt" >&2
      tail -n 20 "$FAKE_HOME/.run.out" >&2
      exit 1
    }
}

_cl_auth() {
  _harness_run_timeout 60 env HOME="$FAKE_HOME" "$CLINE_BIN" auth \
    --provider openai-compatible \
    --apikey sk-fake \
    --modelid mock-model \
    --baseurl "http://127.0.0.1:$MOCK_PORT/v1" >"$FAKE_HOME/.run.out" 2>&1 || {
      echo "cline auth failed" >&2
      tail -n 20 "$FAKE_HOME/.run.out" >&2
      exit 1
    }
}

_cl_scenario_base_turn() {
  echo "cline: base turn"
  # Cline lists skill names only. The leading space keeps core's `web-ui` citation from matching.
  _cl_run "say hello please"
  _harness_assert "say hello please" \
    "Working agreement" \
    "Cline specifics" \
    "Plan first: explore, analyze" \
    "prior-plans" \
    "terraform" \
    " web-ui" \
    "posix-shell"
}

main() {
  # shellcheck source=bin/harness/common.sh
  . "$REPO_DIR/bin/harness/common.sh"

  CLINE_BIN=$(_harness_resolve_bin "${CLINE_BIN:-}" "cline")
  readonly CLINE_BIN
  if [ -z "$CLINE_BIN" ]; then
    echo "cline binary not found, skipping Cline harness test" >&2
    return 0
  fi

  _cl_auth
  _cl_scenario_base_turn

  echo "cline: all assertions passed"
}

main "$@"
