#!/bin/sh
# Builds each harness's rules file from core/working-agreement.md plus its overlay,
# then symlinks the build output and the per-harness config into place. Idempotent:
# re-running just regenerates and re-points the links, and removes the link of a row that has
# left `links` since the last run (see _install_prune_link). Never touches
# ~/.claude/settings.local.json or anything else these repos' dotfiles don't own,
# except ~/.claude/settings.json, which is merged (see _install_settings),
# ~/.gemini/config/mcp_config.json, where funes is registered for Antigravity, and
# ~/.gemini/config/hooks.json, where pentimento is registered for Antigravity. Clones the
# configured config and plans repositories into their directories if those are absent or
# empty. Claude Code's funes integration comes from `funes add claude`.
set -eu

readonly FUNES_BIN="$HOME/.local/bin/funes"
readonly PENTIMENTO_BIN="$HOME/.local/bin/pentimento"
readonly PLANS_DIR="${AGENT_PLANS_DIR:-$HOME/.claude/plans}"
# A copy of `links` as last installed, so a later run can tell which rows have left it.
readonly LINKS_MANIFEST="$HOME/.claude/.agent-settings-links"

_install_missing_tools() {
  _imt_missing=""
  for _imt_tool in "$@"; do
    command -v "$_imt_tool" >/dev/null 2>&1 || _imt_missing="$_imt_missing $_imt_tool"
  done
  printf '%s' "$_imt_missing"
}

_install_warn_claude_version() {
  command -v claude >/dev/null 2>&1 || return 0
  _iwcv_want=$(jq -r '.devDependencies["@anthropic-ai/claude-code"] // empty' "$REPO_DIR/package.json")
  _iwcv_have=$(claude --version 2>/dev/null || true)
  _iwcv_have="${_iwcv_have%% *}"
  if [ -n "$_iwcv_want" ] && [ "$_iwcv_have" != "$_iwcv_want" ]; then
    echo "warning: claude is ${_iwcv_have:-unreadable}, package.json pins $_iwcv_want" >&2
  fi
}

_install_warn_funes_integration() {
  [ -x "$FUNES_BIN" ] || return 0
  if ! jq -e '.enabledPlugins["funes@huggingface"] == true' "$HOME/.claude/settings.json" >/dev/null 2>&1; then
    echo 'warning: funes is not added to Claude Code; see docs/FUNES.md "How do I set up a new machine?"' >&2
  fi
}

_install_warn_optional() {
  _iwo_missing=$(_install_missing_tools uv npx)
  [ -x "$PENTIMENTO_BIN" ] || _iwo_missing="$_iwo_missing $PENTIMENTO_BIN"
  [ -x "$FUNES_BIN" ] || _iwo_missing="$_iwo_missing $FUNES_BIN"
  if [ -n "$_iwo_missing" ]; then
    echo "warning: optional tools not found:$_iwo_missing" >&2
  fi
  if [ -z "$(git config --global user.name || true)" ] || [ -z "$(git config --global user.email || true)" ]; then
    echo "warning: no global git identity; set user.name and user.email" >&2
  fi
  _install_warn_claude_version
  _install_warn_funes_integration
}

_install_preflight() {
  _ip_required="git jq python3 ssh"
  if [ "$(uname -s)" = Linux ]; then
    _ip_required="$_ip_required bwrap socat"
  fi
  # shellcheck disable=SC2086 # the list is split on purpose
  _ip_missing=$(_install_missing_tools $_ip_required)
  if [ -n "$_ip_missing" ]; then
    echo "missing required tools:$_ip_missing" >&2
    exit 1
  fi
  _install_warn_optional
}

_install_backup_name() {
  _ibn_path="$1"
  _ibn_backup="${_ibn_path}.bak"
  if [ -e "$_ibn_backup" ] || [ -L "$_ibn_backup" ]; then
    _ibn_backup="${_ibn_path}.bak.$(date +%Y%m%d%H%M%S)"
    if [ -e "$_ibn_backup" ] || [ -L "$_ibn_backup" ]; then
      _ibn_backup="${_ibn_backup}.$$"
    fi
  fi
  printf '%s\n' "$_ibn_backup"
}

_install_link() {
  _install_link_target="$1"
  _install_link_path="$2"
  _install_link_src="$REPO_DIR/$_install_link_target"
  if [ ! -e "$_install_link_src" ] && [ ! -L "$_install_link_src" ]; then
    echo "Missing link target in repo: $_install_link_src" >&2
    exit 1
  fi
  _install_link_full=$(_as_link_dest "$HOME" "$_install_link_path")
  mkdir -p "$(dirname "$_install_link_full")"
  if [ -e "$_install_link_full" ] && [ ! -L "$_install_link_full" ]; then
    _install_link_backup=$(_install_backup_name "$_install_link_full")
    echo "target exists at $_install_link_full; moving to $_install_link_backup" >&2
    mv "$_install_link_full" "$_install_link_backup"
  fi
  ln -sfn "$_install_link_src" "$_install_link_full"
  printf 'linked: %s -> %s\n' "$_install_link_full" "$_install_link_src"
}

_install_print_dest() {
  _as_link_dest "$HOME" "$2"
}

# Removes the link made for manifest row "$1 $2" unless $3, the current destinations, lists
# it. Only a symlink that still points at the row's target in this checkout is removed.
_install_prune_link() {
  _ipl_full=$(_as_link_dest "$HOME" "$2")
  if printf '%s\n' "$3" | grep -qxF -- "$_ipl_full"; then
    return 0
  fi
  [ -L "$_ipl_full" ] || return 0
  _ipl_points=$(readlink "$_ipl_full")
  [ "$_ipl_points" = "$REPO_DIR/$1" ] || return 0
  rm -f "$_ipl_full"
  printf 'pruned: %s\n' "$_ipl_full"
}

_install_prune_links() {
  [ -e "$LINKS_MANIFEST" ] || [ -L "$LINKS_MANIFEST" ] || return 0
  if ! _as_each_table_row "$LINKS_MANIFEST" : 2>/dev/null; then
    echo "cannot prune links: $LINKS_MANIFEST is unreadable or malformed; fix or remove it and re-run" >&2
    exit 1
  fi
  _ipls_current=$(_as_each_table_row "$REPO_DIR/links" _install_print_dest)
  _as_each_table_row "$LINKS_MANIFEST" _install_prune_link "$_ipls_current"
}

_install_record_links() {
  cp "$REPO_DIR/links" "$LINKS_MANIFEST.tmp.$$"
  mv -f "$LINKS_MANIFEST.tmp.$$" "$LINKS_MANIFEST"
}

_install_build_rules_file() {
  _install_build_overlay="$1"
  _install_build_out="$2"
  _install_build_tmp="$_install_build_out.tmp.$$"
  mkdir -p "$(dirname "$_install_build_out")"
  "$REPO_DIR/bin/build-rules.sh" "$_install_build_overlay" >"$_install_build_tmp"
  mv -f "$_install_build_tmp" "$_install_build_out"
}

_install_remove_build_tmp() {
  rm -f "$REPO_DIR/$2.tmp.$$" 2>/dev/null || true
}

_install_build_harness() {
  _install_build_rules_file "$1" "$REPO_DIR/$2"
}

_install_cleanup() {
  if [ -r "$REPO_DIR/harnesses" ]; then
    _as_each_table_row "$REPO_DIR/harnesses" _install_remove_build_tmp 2>/dev/null || true
  fi
  rm -f "$LINKS_MANIFEST.tmp.$$" "$HOME/.claude/settings.json.tmp.$$" \
    "$HOME/.gemini/config/mcp_config.json.tmp.$$" \
    "$HOME/.gemini/config/hooks.json.tmp.$$" 2>/dev/null || true
}

# settings.json is merged, not linked: Claude Code and plugins write per-machine keys
# into ~/.claude/settings.json, so the repo's file is a baseline whose keys win on
# conflict while every other key is kept. A key deleted from the repo is not removed.
_install_settings() {
  _install_settings_src="$REPO_DIR/dot-claude/settings.json"
  _install_settings_dest="$HOME/.claude/settings.json"
  _install_settings_tmp="$_install_settings_dest.tmp.$$"
  mkdir -p "$HOME/.claude"
  if [ -L "$_install_settings_dest" ]; then
    if [ -e "$_install_settings_dest" ]; then
      cp -L "$_install_settings_dest" "$_install_settings_tmp"
      rm -f "$_install_settings_dest"
      mv "$_install_settings_tmp" "$_install_settings_dest"
    else
      rm -f "$_install_settings_dest"
    fi
  fi
  # shellcheck disable=SC2016 # $repo is a jq --slurpfile variable, not shell expansion
  _as_merge_json "$_install_settings_dest" "settings.json" \
    --slurpfile repo "$_install_settings_src" '(. // {}) * $repo[0]'
  cksum <"$_install_settings_src" >"$HOME/.claude/.agent-settings-settings.cksum"
  echo "merged: $_install_settings_dest <- $_install_settings_src"
}

_install_funes_antigravity_mcp() {
  _install_agy_dir="$HOME/.gemini/config"
  _install_agy_file="$_install_agy_dir/mcp_config.json"
  if [ ! -d "$_install_agy_dir" ] || [ ! -x "$FUNES_BIN" ]; then
    echo "skipped: funes Antigravity MCP ($_install_agy_dir or $FUNES_BIN not found)"
    return
  fi
  if [ -s "$_install_agy_file" ]; then
    _as_validate_json_object "$_install_agy_file" "mcp_config.json"
    _install_agy_command=$(jq -r '.mcpServers.funes.command // empty' "$_install_agy_file")
    if [ -n "$_install_agy_command" ] && command -v "$_install_agy_command" >/dev/null 2>&1; then
      return
    fi
  fi
  # shellcheck disable=SC2016 # $funes is a jq --arg variable, not shell expansion
  _as_merge_json "$_install_agy_file" "mcp_config.json" \
    --arg funes "$FUNES_BIN" \
    '.mcpServers.funes = ((.mcpServers.funes // {}) + {command: $funes, args: ["mcp"]})'
  echo "registered: funes Antigravity MCP"
}

_install_pentimento_antigravity_hook() {
  _install_agy_hook_dir="$HOME/.gemini/config"
  _install_agy_hook_file="$_install_agy_hook_dir/hooks.json"
  if [ ! -d "$_install_agy_hook_dir" ] || [ ! -x "$PENTIMENTO_BIN" ]; then
    echo "skipped: pentimento Antigravity hook ($_install_agy_hook_dir or $PENTIMENTO_BIN not found)"
    return
  fi
  _install_agy_hook_cmd="\"$PENTIMENTO_BIN\" hook"
  _install_agy_stop_cmd="\"$REPO_DIR/bin/antigravity-stop-plan.sh\""
  _install_agy_hook_matcher='write_file|edit_file|write_to_file|.*replace_file_content'
  _install_agy_hook_entry=$(jq -n --arg cmd "$_install_agy_hook_cmd" --arg stop_cmd "$_install_agy_stop_cmd" --arg matcher "$_install_agy_hook_matcher" \
    '{PostToolUse: [{matcher: $matcher, hooks: [{type: "command", command: $cmd}]}], Stop: [{type: "command", command: $stop_cmd}]}')
  if [ -s "$_install_agy_hook_file" ]; then
    _as_validate_json_object "$_install_agy_hook_file" "hooks.json"
    if jq -e --argjson entry "$_install_agy_hook_entry" '.pentimento == $entry' "$_install_agy_hook_file" >/dev/null 2>&1; then
      return
    fi
  fi
  # shellcheck disable=SC2016 # $entry is a jq --argjson variable, not shell expansion
  _as_merge_json "$_install_agy_hook_file" "hooks.json" \
    --argjson entry "$_install_agy_hook_entry" \
    '.pentimento = $entry'
  echo "registered: pentimento Antigravity hook"
}

# Clones remote $2 into directory $3 unless that is already a checkout; $1 labels the output.
_install_clone() {
  _ic_label="$1"
  _ic_remote="$2"
  _ic_dir="$3"
  if [ -e "$_ic_dir/.git" ]; then
    return
  fi
  if [ -e "$_ic_dir" ] && [ -n "$(ls -A "$_ic_dir")" ]; then
    echo "skipped: $_ic_label clone ($_ic_dir is not empty; move it aside, re-run, and copy the files back)"
    return
  fi
  # An unknown host, a locked key, or missing credentials fail instead of stalling.
  if ! (_as_unattended_git_env "$HOME" && git clone --quiet "$_ic_remote" "$_ic_dir"); then
    echo "skipped: $_ic_label clone (cannot clone $_ic_remote)"
    return
  fi
  echo "cloned: $_ic_dir <- $_ic_remote"
}

_install_config_repo() {
  [ -n "${AGENT_SETTINGS_CONFIG_REMOTE:-}" ] || return 0
  _icr_dir=$(_as_config_dir)
  _install_clone config "$AGENT_SETTINGS_CONFIG_REMOTE" "$_icr_dir"
}

_install_plans_repo() {
  _ipr_remote=$(_as_plans_remote)
  if [ -n "$_ipr_remote" ]; then
    _install_clone plans "$_ipr_remote" "$PLANS_DIR"
  elif [ ! -e "$PLANS_DIR/.git" ]; then
    echo "skipped: plans clone (no plans-remote configured)"
  fi
}

main() {
  REPO_DIR=$(cd -P -- "$(dirname "$0")" && pwd -P)
  readonly REPO_DIR
  _install_preflight
  # shellcheck source=bin/lib/common.sh
  . "$REPO_DIR/bin/lib/common.sh"
  trap '_install_cleanup' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  _as_each_table_row "$REPO_DIR/harnesses" _install_build_harness
  _install_prune_links
  _as_each_table_row "$REPO_DIR/links" _install_link
  _install_record_links

  _install_settings
  _install_funes_antigravity_mcp
  _install_pentimento_antigravity_hook
  # The config repository comes first: its table names the plans remote.
  _install_config_repo
  _install_plans_repo
}

main "$@"
