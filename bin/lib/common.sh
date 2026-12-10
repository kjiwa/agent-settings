#!/bin/sh
# Shared POSIX helpers for table iteration, the config table, link path resolution, symlink
# verification, build-artifact comparison, unattended git, lock files, sync hook logging,
# SessionStart warnings, and JSON file merging. Sourced by install.sh, bin/check.sh, and
# dot-claude/hooks/{check-audit,check-funes,check-links,check-sync,guard-github,pin-model,sync-plans,sync-settings}.sh.

# Prints the SSH command git would use in directory $1, with prompting disabled and
# timeouts that end a stalled connection.
_as_batch_ssh() {
  _abs_ssh=${GIT_SSH_COMMAND:-$(git -C "$1" config core.sshCommand || printf 'ssh')}
  printf '%s -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=3\n' "$_abs_ssh"
}

# Makes git in directory $1 fail instead of prompting, for the rest of the current shell.
_as_unattended_git_env() {
  GIT_SSH_COMMAND=$(_as_batch_ssh "$1")
  export GIT_SSH_COMMAND GIT_TERMINAL_PROMPT=0
}

_as_lock_create() {
  (set -C && printf '%s\n' "$$" >"$1") 2>/dev/null
}

# Takes lock file $1 for this process. Returns 1 if a live process holds it, 2 if it cannot
# be created. A lock whose holder is dead, or that is over 30 minutes old (a hung holder),
# is taken over. Takeover is not atomic: contenders that judge the same lock stale at the
# same moment can each take it. find -mmin is not POSIX but BSD and GNU find both have it;
# without it a lock is never taken over for its age.
_as_lock() {
  _al_file="$1"
  _as_lock_create "$_al_file" && return 0
  if kill -0 "$(cat "$_al_file" 2>/dev/null)" 2>/dev/null &&
    [ -z "$(find "$_al_file" -mmin +30 2>/dev/null)" ]; then
    return 1
  fi
  rm -f "$_al_file"
  _as_lock_create "$_al_file" && return 0
  [ -e "$_al_file" ] || return 2
  return 1
}

# Releases lock file $1 unless another process has taken it over.
_as_unlock() {
  if [ "$(cat "$1" 2>/dev/null)" = "$$" ]; then
    rm -f "$1"
  fi
}

# The _as_sync_* helpers serve the sync hooks, which set SYNC_NAME (the log tag) and LOCK_FILE
# first. check-sync.sh reads each tag's last line that is not a "note: " and warns on
# "error: ".

# Marks an exit whose error is already logged. It propagates out of the command substitutions
# that _as_sync_fail runs in.
readonly AS_REPORTED_RC=90

_as_sync_log() {
  printf '%s %s: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SYNC_NAME" "$1"
}

_as_sync_fail() {
  _as_sync_log "error: $1" >&2
  exit "$AS_REPORTED_RC"
}

# EXIT trap. Every failing exit logs an error, including one no step reported.
_as_sync_on_exit() {
  _asoe_rc=$?
  _as_unlock "$LOCK_FILE"
  case "$_asoe_rc" in
    0) ;;
    "$AS_REPORTED_RC") _asoe_rc=1 ;;
    *) _as_sync_log "error: sync exited $_asoe_rc" >&2 ;;
  esac
  exit "$_asoe_rc"
}

# Takes LOCK_FILE, or logs a note and exits 0 when another run holds it.
_as_sync_lock() {
  _asl_rc=0
  _as_lock "$LOCK_FILE" || _asl_rc=$?
  case "$_asl_rc" in
    0) ;;
    1)
      _as_sync_log "note: another sync is running; skipped"
      exit 0
      ;;
    *) exit "$_asl_rc" ;;
  esac
}

# Calls "$2" in the current shell with the two fields of each row of table file $1, then any
# further arguments. Skips blank and # lines; a row without a second field is an error.
_as_each_table_row() {
  _aetr_file="$1"
  _aetr_call="$2"
  shift 2
  _aetr_blank=$(printf ' \t')
  while IFS="$_aetr_blank" read -r _aetr_first _aetr_rest || [ -n "$_aetr_first" ]; do
    case "$_aetr_first" in
      "" | \#*) continue ;;
    esac
    if [ -z "$_aetr_rest" ]; then
      echo "Malformed ${_aetr_file##*/} entry (missing second field): $_aetr_first" >&2
      return 1
    fi
    "$_aetr_call" "$_aetr_first" "$_aetr_rest" "$@"
  done <"$_aetr_file"
}

# The per-user directory holding the config table, optionally a checkout of its own.
_as_config_dir() {
  printf '%s\n' "${XDG_CONFIG_HOME:-$HOME/.config}/agent-settings"
}

_as_config_match() {
  [ "$1" != "$3" ] || printf '%s\n' "$2"
}

_as_dangling_link() {
  [ -L "$1" ] && [ ! -e "$1" ]
}

# Prints the value of key $1 in the config table, or nothing when the key or table is absent.
_as_config_get() {
  _acg_dir=$(_as_config_dir)
  _acg_file="$_acg_dir/config"
  # A dangling link falls through to the read, which fails.
  [ -e "$_acg_file" ] || _as_dangling_link "$_acg_file" || _as_dangling_link "$_acg_dir" || return 0
  _as_each_table_row "$_acg_file" _as_config_match "$1"
}

# Prints the plans repository's remote, or nothing when none is configured.
_as_plans_remote() {
  _apr_remote=${AGENT_PLANS_REMOTE:-$(_as_config_get plans-remote)} || return
  printf '%s\n' "$_apr_remote"
}

_as_link_dest() {
  _ald_home="$1"
  _ald_path="$2"
  _ald_path="${_ald_path#\~/}"
  _ald_path="${_ald_path#/}"
  printf '%s\n' "$_ald_home/$_ald_path"
}

_as_link_ok() {
  _alo_repo="$1"
  _alo_home="$2"
  _alo_target="$3"
  _alo_path="$4"
  _alo_full=$(_as_link_dest "$_alo_home" "$_alo_path")
  _alo_want="$_alo_repo/$_alo_target"
  [ -L "$_alo_full" ] && [ -e "$_alo_full" ] && [ "$(readlink "$_alo_full")" = "$_alo_want" ]
}

# Returns 0 if artifact matches build-rules.sh output, 1 if missing or stale,
# 2 if build-rules.sh or reading the artifact fails.
_as_build_matches() {
  _abm_repo="$1"
  _abm_overlay="$2"
  _abm_artifact="$3"
  [ -f "$_abm_artifact" ] || return 1
  _abm_out=$("$_abm_repo/bin/build-rules.sh" "$_abm_overlay" && printf 'x') || return 2
  _abm_have=$(cat "$_abm_artifact" && printf 'x') || return 2
  [ "$_abm_out" = "$_abm_have" ]
}

# Escapes $1 for a JSON string, replacing control characters with spaces.
_as_json_escape() {
  _aje_str=$({ printf '%s' "$1" | tr '\000-\037' ' '; printf '\n'; } | sed 's/\\/\\\\/g; s/"/\\"/g')
  printf '%s' "$_aje_str"
}

# Prints SessionStart hook JSON showing message $1 to the user and asking the model to
# repeat it, preceded there by $2. SessionStart cannot block, and its exit-2 stderr
# reaches only the user, so stdout JSON is the way to reach both.
_as_session_start_warning() {
  _assw_context="Before doing anything else, tell the user this warning verbatim: $2$1"
  if command -v jq >/dev/null 2>&1; then
    jq -n --arg sys "$1" --arg ctx "$_assw_context" \
      '{"systemMessage": $sys, "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": $ctx}}'
  else
    _assw_system=$(_as_json_escape "$1")
    _assw_context=$(_as_json_escape "$_assw_context")
    printf '{"systemMessage": "%s", "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "%s"}}\n' \
      "$_assw_system" "$_assw_context"
  fi
}

_as_validate_json_object() {
  _avjo_file="$1"
  _avjo_label="$2"
  if [ ! -r "$_avjo_file" ]; then
    echo "cannot merge $_avjo_label: $_avjo_file is not readable; fix permissions and re-run" >&2
    exit 1
  fi
  if ! jq -e 'type == "object"' "$_avjo_file" >/dev/null 2>&1; then
    echo "cannot merge $_avjo_label: $_avjo_file is not a JSON object; fix or move it and re-run" >&2
    exit 1
  fi
}

_as_merge_json() {
  _amj_file="$1"
  _amj_label="$2"
  shift 2
  _amj_tmp="$_amj_file.tmp.$$"
  if [ -s "$_amj_file" ]; then
    _as_validate_json_object "$_amj_file" "$_amj_label"
    cp -p "$_amj_file" "$_amj_tmp"
    chmod u+w "$_amj_tmp"
    jq "$@" "$_amj_file" >"$_amj_tmp"
  else
    jq -n "$@" >"$_amj_tmp"
  fi
  mv -f "$_amj_tmp" "$_amj_file"
}
