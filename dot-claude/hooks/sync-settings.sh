#!/bin/sh
# SessionStart hook: fast-forwards the config checkout, if there is one, and the agent-settings
# checkout to origin/main, then reinstalls the latter. Acts only on a clean, settled checkout of
# main. Prints a timestamped outcome line for each checkout, tagged sync-config or
# sync-settings, or a note when it skips one. Exits non-zero when either sync failed.
set -eu

# The log tag. The config subshell sets its own.
SYNC_NAME=sync-settings
readonly SETTINGS_DIR="${AGENT_SETTINGS_DIR:-$(cd -P -- "$(dirname "$0")/../.." && pwd -P)}"
# The commit whose install.sh last succeeded here. A run installs whenever HEAD differs, so
# a failed install is retried and a pull made by hand is installed.
readonly INSTALLED_FILE="$HOME/.claude/.agent-settings-installed"
# Set once SETTINGS_DIR is known to be a checkout.
LOCK_FILE=""
# Set when SETTINGS_DIR's fetch failed. The run still installs what it holds, then fails.
FETCH_FAILED=""
# Set when the config checkout could not be synced. The run still syncs SETTINGS_DIR, then fails.
CONFIG_FAILED=""
# Set when install.sh ran.
INSTALLED=""

# $2, when given, names the checkout the note is about.
_settings_skip() {
  _as_sync_log "note: skipped ${2:+$2 }($1)"
}

# Prints what checkout $1 is on.
_settings_head() {
  _sh_branch=$(git -C "$1" symbolic-ref --quiet --short HEAD || :)
  printf '%s\n' "${_sh_branch:-a detached HEAD}"
}

# Returns 1, after a note, unless checkout $1 is on main, clean and settled. $2 as above.
_settings_require_ready() {
  _srr_head=$(_settings_head "$1")
  if [ "$_srr_head" != main ]; then
    _settings_skip "on $_srr_head, not main" "${2:-}"
    return 1
  fi
  _srr_git=$(git -C "$1" rev-parse --absolute-git-dir) || _as_sync_fail "cannot read $1"
  if [ -d "$_srr_git/rebase-merge" ] || [ -d "$_srr_git/rebase-apply" ] ||
    [ -e "$_srr_git/MERGE_HEAD" ] || [ -e "$_srr_git/CHERRY_PICK_HEAD" ]; then
    _settings_skip "a rebase, merge, or cherry-pick is in progress" "${2:-}"
    return 1
  fi
  _srr_status=$(git -C "$1" status --porcelain) || _as_sync_fail "git status failed in $1"
  if [ -n "$_srr_status" ]; then
    _settings_skip "uncommitted changes" "${2:-}"
    return 1
  fi
}

_settings_fetch() {
  # A background hook has nobody to answer a prompt. The subshell keeps one checkout's
  # core.sshCommand from reaching the next.
  (_as_unattended_git_env "$1" && git -C "$1" fetch --quiet origin >&2)
}

_settings_short() {
  git -C "$SETTINGS_DIR" rev-parse --short "$1"
}

# Fast-forwards main in checkout $1 to origin/main when it is behind.
_settings_fast_forward() {
  _sff_old=$(git -C "$1" rev-parse HEAD)
  _sff_new=$(git -C "$1" rev-parse origin/main) || _as_sync_fail "origin/main not found in $1"
  [ "$_sff_old" != "$_sff_new" ] || return 0
  git -C "$1" merge-base --is-ancestor "$_sff_old" "$_sff_new" ||
    _as_sync_fail "$1 is ahead of or has diverged from origin/main; reconcile it by hand"
  git -C "$1" merge --quiet --ff-only origin/main >&2 ||
    _as_sync_fail "git merge --ff-only failed in $1; the next run retries"
}

_settings_pull() {
  if _settings_fetch "$SETTINGS_DIR"; then
    _settings_fast_forward "$SETTINGS_DIR"
  else
    FETCH_FAILED=1
  fi
}

# Nobody works on a branch in the config checkout, so one left there is a fault to report.
_settings_require_config_main() {
  _srcm_head=$(_settings_head "$1")
  [ "$_srcm_head" = main ] || _as_sync_fail "config checkout $1 is on $_srcm_head, not main"
}

_settings_pull_config() {
  _spc_dir=$(_as_config_dir)
  if [ ! -e "$_spc_dir/.git" ]; then
    # An outcome, so that an error does not outlive the checkout.
    _as_sync_log "no config checkout; skipped"
    return 0
  fi
  _settings_require_config_main "$_spc_dir"
  _settings_require_ready "$_spc_dir" "config checkout" || return 0
  _settings_fetch "$_spc_dir" || _as_sync_fail "git fetch failed in $_spc_dir; the next run retries"
  _settings_fast_forward "$_spc_dir"
  _as_sync_log "synced"
}

# The subshell confines a failure's exit. It is not tested directly, which would turn set -e off
# inside it.
_settings_try_config() {
  set +e
  # shellcheck disable=SC2030 # both are meant to stay in the subshell
  (
    set -e
    SYNC_NAME=sync-config
    # The lock is the parent's, and $$ here names the parent.
    LOCK_FILE=""
    trap _as_sync_on_exit EXIT
    _settings_pull_config
  )
  _stc_rc=$?
  set -e
  [ "$_stc_rc" -eq 0 ] || CONFIG_FAILED=1
}

# Runs install.sh unless it already succeeded at HEAD, commit $1.
_settings_install() {
  [ "$(cat "$INSTALLED_FILE" 2>/dev/null)" != "$1" ] || return 0
  "$SETTINGS_DIR/install.sh" >&2 ||
    _as_sync_fail "install.sh failed at $(_settings_short "$1"); the next run retries"
  printf '%s\n' "$1" >"$INSTALLED_FILE"
  INSTALLED=1
}

_settings_require_fetched() {
  [ -z "$FETCH_FAILED" ] || _as_sync_fail "git fetch failed in $SETTINGS_DIR; the next run retries"
}

# Logs the outcome of a run that moved HEAD from commit $1 to commit $2.
_settings_report() {
  _settings_require_fetched
  if [ "$1" != "$2" ]; then
    _as_sync_log "pulled $(_settings_short "$1")..$(_settings_short "$2")${INSTALLED:+, installed}"
  elif [ -n "$INSTALLED" ]; then
    _as_sync_log "installed $(_settings_short "$2")"
  else
    _as_sync_log "up to date"
  fi
}

_settings_sync() {
  _ss_old=$(git -C "$SETTINGS_DIR" rev-parse HEAD)
  _settings_pull
  _ss_new=$(git -C "$SETTINGS_DIR" rev-parse HEAD)
  _settings_install "$_ss_new"
  _settings_report "$_ss_old" "$_ss_new"
}

main() {
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  trap _as_sync_on_exit EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  # An enclosing repository must not count.
  if [ ! -e "$SETTINGS_DIR/.git" ]; then
    _settings_skip "$SETTINGS_DIR is not a git checkout"
    exit 0
  fi
  # One lock, held for both checkouts.
  LOCK_FILE="$(git -C "$SETTINGS_DIR" rev-parse --absolute-git-dir)/sync-settings.lock"
  _as_sync_lock
  _settings_try_config
  if _settings_require_ready "$SETTINGS_DIR"; then
    _settings_sync
  fi
  # The config subshell has logged its error.
  [ -z "$CONFIG_FAILED" ] || exit "$AS_REPORTED_RC"
}

main "$@"
