#!/bin/sh
# SessionStart hook: warn when a model that replied in the last day is not listed in
# audited-models, meaning the instructions have had no prompt audit for it. Models come from
# transcripts because the hook payload reports opusplan's executing model even in plan mode.
# Always exits 0, silent when every model is listed or there are no recent transcripts.
set -eu

# Prints the models that replied in the last day, from the transcripts under $2, using the
# awk program $1. The mtime filter only skips files that cannot hold such a reply.
_audit_recent_models() {
  _arm_since=$(jq -nr 'now - 86400 | todate') || return 1
  _arm_models=$(LC_ALL=C find -H "$2" -mindepth 2 -maxdepth 2 -name '*.jsonl' -mmin -1440 \
    -exec awk -v since="$_arm_since" -f "$1" {} +) || return 1
  [ -n "$_arm_models" ] || return 0
  printf '%s\n' "$_arm_models" | LC_ALL=C sort -u
}

# Prints the models in $1 that file $2 does not list, space-separated.
_audit_unlisted() {
  _au_rc=0
  _au_models=$(printf '%s\n' "$1" | grep -vxF -f "$2") || _au_rc=$?
  [ "$_au_rc" -le 1 ] || return 1
  printf '%s' "$_au_models" | tr '\n' ' '
}

_audit_warn() {
  _as_session_start_warning "$1" "" || true
}

_audit_report() {
  _ar_projects="$HOME/.claude/projects"
  _ar_list="$2/audited-models"
  [ -d "$_ar_projects" ] || return 0
  if ! _ar_models=$(_audit_recent_models "$1" "$_ar_projects"); then
    _audit_warn "agent-settings could not scan $_ar_projects for models that need a prompt audit."
    return 0
  fi
  [ -n "$_ar_models" ] || return 0
  if [ ! -r "$_ar_list" ] || ! _ar_unlisted=$(_audit_unlisted "$_ar_models" "$_ar_list"); then
    _audit_warn "agent-settings audited-models is missing or unreadable at $_ar_list."
    return 0
  fi
  [ -n "$_ar_unlisted" ] || return 0
  _audit_warn "agent-settings has no prompt audit for: $_ar_unlisted -- run /doctor prompt-audit, then add them to $_ar_list and commit and push it."
}

main() {
  _main_dir=$(cd -P -- "$(dirname "$0")" && pwd -P)
  _main_repo=$(cd -P -- "$_main_dir/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  _audit_report "$_main_dir/recent-models.awk" "$_main_repo"
  exit 0
}

main "$@"
