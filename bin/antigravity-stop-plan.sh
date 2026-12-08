#!/bin/sh
# Antigravity Stop hook: runs `pentimento backfill --quiet --only` on any
# sidecar-backed plan artifacts in the conversation's artifact directory, starts
# the plans repository sync in the background, and nudges once if a completed
# child plan's parent was not updated this session.
set -eu

readonly PENTIMENTO_BIN="$HOME/.local/bin/pentimento"
# Tab is IFS whitespace, so `read` would collapse the empty fields of an absent key.
FIELD_SEP=$(printf '\037')
readonly FIELD_SEP

_stop_emit_allow() {
  printf '{}\n'
}

_stop_parse_payload() {
  _spp_payload="$1"
  printf '%s' "$_spp_payload" | python3 "$(dirname "$0")/antigravity_stop_fields.py"
}

_stop_find_plans() {
  _sfp_dir="$1"
  for _sfp_path in "$_sfp_dir"/*.md; do
    [ -f "$_sfp_path" ] || continue
    case "$(basename "$_sfp_path")" in
      task.md | walkthrough.md) continue ;;
    esac
    [ -f "${_sfp_path}.metadata.json" ] || continue
    printf '%s\n' "$_sfp_path"
  done
}

_stop_backfill_plans() {
  _sbp_plans="$1"
  printf '%s\n' "$_sbp_plans" | while IFS= read -r _sbp_path; do
    [ -n "$_sbp_path" ] || continue
    "$PENTIMENTO_BIN" backfill --quiet --only "$_sbp_path" >/dev/null 2>&1 || true
  done
}

_stop_sync_plans() {
  # Detached from stdout, so the harness reading the hook's JSON does not wait on the push.
  nohup "$(dirname "$0")/../dot-claude/hooks/sync-plans.sh" \
    >>"$HOME/.claude/plans-sync.log" 2>&1 </dev/null &
}

_stop_check_parent_nudge() {
  _scpn_conv_id="$1"
  _scpn_plans="$2"
  _scpn_list=$("$PENTIMENTO_BIN" list --format json 2>/dev/null) || {
    _stop_emit_allow
    return
  }
  printf '%s' "$_scpn_list" |
    python3 "$(dirname "$0")/antigravity_stop_nudge.py" "$_scpn_conv_id" "${TMPDIR:-/tmp}" "$_scpn_plans" || _stop_emit_allow
}

_stop_available() {
  [ -x "$PENTIMENTO_BIN" ] && command -v python3 >/dev/null 2>&1
}

_stop_is_idle_stop() {
  [ "$1" = "NO_TOOL_CALL" ] && [ "$2" = "true" ] && [ -d "$3" ]
}

_stop_finish() {
  _sf_cont="$1"
  _sf_conv_id="$2"
  _sf_plans="$3"
  _stop_backfill_plans "$_sf_plans"

  if [ "$_sf_cont" = "true" ]; then
    _stop_emit_allow
  else
    _stop_check_parent_nudge "$_sf_conv_id" "$_sf_plans"
  fi

  # Last: the pull rewrites the mtimes the nudge compares.
  _stop_sync_plans
}

_stop_handle() {
  _sh_parsed=$(_stop_parse_payload "$1")
  if [ -z "$_sh_parsed" ]; then
    _stop_emit_allow
    return
  fi

  IFS=$FIELD_SEP read -r _sh_reason _sh_idle _sh_cont _sh_conv_id _sh_artifact_dir <<EOF
$_sh_parsed
EOF

  if ! _stop_is_idle_stop "$_sh_reason" "$_sh_idle" "$_sh_artifact_dir"; then
    _stop_emit_allow
    return
  fi

  _sh_plans=$(_stop_find_plans "$_sh_artifact_dir")
  if [ -z "$_sh_plans" ]; then
    _stop_emit_allow
    return
  fi

  _stop_finish "$_sh_cont" "$_sh_conv_id" "$_sh_plans"
}

main() {
  _main_payload=$(cat)

  if ! _stop_available; then
    _stop_emit_allow
    return
  fi

  _stop_handle "$_main_payload"
}

main "$@"
