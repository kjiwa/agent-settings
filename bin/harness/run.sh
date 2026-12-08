#!/bin/sh
# Runs a per-harness hermetic runtime test: builds a scratch $HOME, installs this
# repo's config into it, starts the local mock API, then dispatches to
# bin/harness/<harness>.sh with FAKE_HOME, MOCK_PORT, CAPTURE_FILE, and TIMEOUT_BIN set.
set -eu

_run_cleanup() {
  _rc_pid="$1"
  _rc_home="$2"
  [ -z "$_rc_pid" ] || kill "$_rc_pid" 2>/dev/null || true
  if [ -n "$_rc_home" ]; then
    _rc_escaped=$(printf '%s' "$_rc_home" | sed 's/[][\\.^$*+?(){}|]/\\&/g')
    pkill -f -- "--cline-hub-daemon --cwd $_rc_escaped" 2>/dev/null || true
    rm -rf "$_rc_home" 2>/dev/null || true
  fi
}

_run_runner_name() {
  case "$1" in
    claude-code) printf '%s\n' "claude_code" ;;
    cline) printf '%s\n' "cline" ;;
    *)
      echo "No runner for harness: $1" >&2
      exit 1
      ;;
  esac
}

_run_repo_dir() {
  _rrd_dir=$(cd -P -- "$(dirname "$1")/.." && pwd -P)
  (cd -P -- "$_rrd_dir/.." && pwd -P)
}

_run_require_runner() {
  if [ ! -x "$1" ]; then
    echo "Runner is not executable: $1" >&2
    exit 1
  fi
}

_run_make_home() {
  _rmh_tmpdir="${TMPDIR:-/tmp}"
  mktemp -d "${_rmh_tmpdir%/}/agent-settings-harness.XXXXXX"
}

_run_find_timeout() {
  command -v timeout || command -v gtimeout || true
}

_run_install_config() {
  # The hermetic HOME holds the only config table install.sh and the hooks may read.
  unset XDG_CONFIG_HOME AGENT_PLANS_REMOTE AGENT_SETTINGS_CONFIG_REMOTE
  # An existing checkout keeps install.sh and the SessionEnd sync off the real plans repo.
  export AGENT_PLANS_DIR="$FAKE_HOME/.claude/plans"
  git init --quiet "$AGENT_PLANS_DIR"
  # The SessionStart sync-settings.sh skips a directory that is not a checkout, so a session
  # never fetches, merges, or installs in the real one.
  export AGENT_SETTINGS_DIR="$FAKE_HOME/not-a-checkout"
  mkdir "$AGENT_SETTINGS_DIR"
  HOME="$FAKE_HOME" "$REPO_DIR/install.sh" >/dev/null
}

_run_stub_security() {
  # claude runs `security find-generic-password` by bare name; the real one raises a
  # keychain "reset to defaults" dialog on macOS when HOME has no login keychain.
  mkdir "$FAKE_HOME/.stub-bin"
  printf '#!/bin/sh\nexit 44\n' >"$FAKE_HOME/.stub-bin/security"
  chmod +x "$FAKE_HOME/.stub-bin/security"
}

_run_start_mock() {
  _rsm_port_file="$1"
  python3 "$REPO_DIR/bin/harness/mock_api.py" "$CAPTURE_FILE" >"$_rsm_port_file" 2>"$FAKE_HOME/.mock.log" &
  printf '%s\n' "$!"
}

_run_wait_port() {
  _rwp_pid="$1"
  _rwp_port_file="$2"
  _rwp_tries=0
  while [ ! -s "$_rwp_port_file" ] && [ "$_rwp_tries" -lt 300 ]; do
    _rwp_tries=$((_rwp_tries + 1))
    kill -0 "$_rwp_pid" 2>/dev/null || {
      echo "mock server exited before binding a port:" >&2
      cat "$FAKE_HOME/.mock.log" >&2
      exit 1
    }
    sleep 1
  done
  if [ ! -s "$_rwp_port_file" ]; then
    echo "mock server did not report a port in time:" >&2
    cat "$FAKE_HOME/.mock.log" >&2
    exit 1
  fi
  cat "$_rwp_port_file"
}

_run_export_env() {
  unset CLAUDE_CONFIG_DIR CLINE_DIR CLINE_DATA_DIR CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_VERTEX ANTHROPIC_MODEL
  NO_PROXY=127.0.0.1
  PATH="$FAKE_HOME/.stub-bin:$PATH"
  export NO_PROXY REPO_DIR FAKE_HOME CAPTURE_FILE MOCK_PORT TIMEOUT_BIN PATH
}

main() {
  if [ $# -ne 1 ]; then
    echo "usage: $0 <claude-code|cline>" >&2
    exit 1
  fi
  _main_runner_name=$(_run_runner_name "$1")
  REPO_DIR=$(_run_repo_dir "$0")
  readonly REPO_DIR
  _main_runner="$REPO_DIR/bin/harness/$_main_runner_name.sh"
  _run_require_runner "$_main_runner"

  FAKE_HOME=$(_run_make_home)
  readonly FAKE_HOME
  CAPTURE_FILE="$FAKE_HOME/.capture.jsonl"
  readonly CAPTURE_FILE
  TIMEOUT_BIN=$(_run_find_timeout)
  readonly TIMEOUT_BIN
  _main_port_file="$FAKE_HOME/.mock.port"
  _main_mock_pid=""

  trap '_run_cleanup "$_main_mock_pid" "$FAKE_HOME"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  _run_install_config
  _run_stub_security
  _main_mock_pid=$(_run_start_mock "$_main_port_file")
  MOCK_PORT=$(_run_wait_port "$_main_mock_pid" "$_main_port_file")
  readonly MOCK_PORT
  _run_export_env
  "$_main_runner"
}

main "$@"
