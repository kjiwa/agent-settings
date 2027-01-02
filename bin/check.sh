#!/bin/sh
# Repository consistency and validation check. Mirrors .github/workflows/check.yml:
# needs `pip install -r requirements.txt` (provides shellcheck and ruff), `npm ci`,
# `npx playwright install chromium`, a prior ./install.sh, and on Linux bubblewrap and socat, plus
# kernel.apparmor_restrict_unprivileged_userns=0 on Ubuntu 24.04+. CLAUDE_BIN
# overrides the harness test binary (defaulting to node_modules/.bin/claude, then PATH).
set -eu

_check_mktemp_dir() {
  _cmd_prefix="$1"
  _cmd_base="${TMPDIR:-/tmp}"
  mktemp -d "${_cmd_base%/}/${_cmd_prefix}.XXXXXX"
}

_check_cleanup_dir() {
  _ccd_dir="$1"
  [ -z "$_ccd_dir" ] || rm -rf "$_ccd_dir" 2>/dev/null || true
}

_check_shell() {
  _check_shell_file="$1"
  _check_shell_require_exec="${2:-1}"
  if [ "$_check_shell_require_exec" -eq 1 ] && [ ! -x "$_check_shell_file" ]; then
    echo "Script is not executable: $_check_shell_file" >&2
    exit 1
  fi
  shellcheck -s sh -x "$_check_shell_file"
}

_check_build() {
  _check_build_overlay="$1"
  _check_build_artifact="$2"
  _check_build_rc=0
  _as_build_matches "$REPO_DIR" "$_check_build_overlay" "$_check_build_artifact" || _check_build_rc=$?
  if [ "$_check_build_rc" -eq 2 ]; then
    echo "Build failed while validating: $_check_build_artifact" >&2
    exit 1
  fi
  if [ "$_check_build_rc" -ne 0 ]; then
    echo "Missing or stale build artifact: $_check_build_artifact (run install.sh to rebuild)" >&2
    exit 1
  fi
}

_check_workflow_runners() {
  _cwr_hits=$(grep -niE 'macos|windows' "$REPO_DIR/.github/workflows/"*.yml || true)
  if [ -n "$_cwr_hits" ]; then
    echo "Workflows must run on ubuntu only (macOS bills at 10x):" >&2
    echo "$_cwr_hits" >&2
    exit 1
  fi
}

_check_markdown() {
  _check_md_file="$1"
  if [ -n "$(tail -c 1 "$_check_md_file")" ]; then
    echo "Missing trailing newline: $_check_md_file" >&2
    exit 1
  fi
}

_cih_count_backups() {
  find "$1/.claude" -maxdepth 1 -name '*.bak*' | wc -l | tr -d ' '
}

_check_table_whitespace() {
  if grep -q "$(printf '\r')" "$1"; then
    echo "Carriage return in $1; tables must be LF-only" >&2
    exit 1
  fi
  if grep -q "$(printf '\t')" "$1"; then
    echo "Tab in $1; tables must be space-separated" >&2
    exit 1
  fi
}

_ctr_collect() {
  _ctr_got="${_ctr_got}[$1|$2|$3]"
}

_check_table_rows() {
  _ctr_dir="$1"
  printf '# comment\n\nalpha one\n  \nbeta two words ~/x\n#skipped row\ngamma last' >"$_ctr_dir/table"
  : >"$_ctr_dir/empty"
  printf 'alpha one\nlonely\n' >"$_ctr_dir/malformed"

  _ctr_got=""
  _as_each_table_row "$_ctr_dir/table" _ctr_collect extra
  if [ "$_ctr_got" != '[alpha|one|extra][beta|two words ~/x|extra][gamma|last|extra]' ]; then
    echo "Table rows check failed: got '$_ctr_got'" >&2
    exit 1
  fi
  _ctr_got=""
  _as_each_table_row "$_ctr_dir/empty" _ctr_collect extra
  if [ -n "$_ctr_got" ]; then
    echo "Table rows check failed: an empty table produced '$_ctr_got'" >&2
    exit 1
  fi
  if _as_each_table_row "$_ctr_dir/malformed" _ctr_collect extra 2>"$_ctr_dir/err"; then
    echo "Table rows check failed: a row without a second field was accepted" >&2
    exit 1
  fi
  if ! grep -q 'Malformed malformed entry (missing second field): lonely' "$_ctr_dir/err"; then
    echo "Table rows check failed: malformed row not reported: $(cat "$_ctr_dir/err")" >&2
    exit 1
  fi
}

# Appends a row to the config table under home $1.
_check_config_row() {
  mkdir -p "$1/.config/agent-settings"
  printf '%s %s\n' "$2" "$3" >>"$1/.config/agent-settings/config"
}

_check_config_expect() {
  _cce_got=$(_as_config_get "$2") || {
    echo "Config table check failed ($1): the read failed" >&2
    exit 1
  }
  if [ "$_cce_got" != "$3" ]; then
    echo "Config table check failed ($1): wanted '$3', got '$_cce_got'" >&2
    exit 1
  fi
}

_check_config_unreadable() {
  if _as_config_get plans-remote >/dev/null 2>&1; then
    echo "Config table check failed ($1): the read succeeded" >&2
    exit 1
  fi
}

# shellcheck disable=SC2030 # the subshell keeps HOME and XDG_CONFIG_HOME out of later suites
_check_config_get() (
  HOME="$1"
  _check_config_expect "no table" plans-remote ""
  _check_config_row "$1" plans-remote git@example.invalid:plans.git
  _check_config_row "$1" github-settings-repo example/github-settings
  _check_config_expect "first row" plans-remote git@example.invalid:plans.git
  _check_config_expect "second row" github-settings-repo example/github-settings
  _check_config_expect "unknown key" other ""

  XDG_CONFIG_HOME="$1/xdg"
  _check_config_expect "XDG_CONFIG_HOME without a table" plans-remote ""
  mkdir -p "$XDG_CONFIG_HOME/agent-settings"
  printf 'plans-remote xdg\n' >"$XDG_CONFIG_HOME/agent-settings/config"
  _check_config_expect "XDG_CONFIG_HOME" plans-remote xdg

  printf 'plans-remote\ttabbed\n\tgithub-settings-repo \t o/r\t\n' >"$XDG_CONFIG_HOME/agent-settings/config"
  _check_config_expect "tab-separated row" plans-remote tabbed
  _check_config_expect "mixed whitespace row" github-settings-repo o/r

  printf 'lonely\n' >"$XDG_CONFIG_HOME/agent-settings/config"
  _check_config_unreadable "malformed table"
  ln -sf "$1/missing" "$XDG_CONFIG_HOME/agent-settings/config"
  _check_config_unreadable "dangling table symlink"
  rm -rf "$XDG_CONFIG_HOME/agent-settings"
  ln -s "$1/missing" "$XDG_CONFIG_HOME/agent-settings"
  _check_config_unreadable "dangling config directory symlink"
)

_check_bare_repo() {
  _cbr_dir="$1"
  git init --quiet --bare --initial-branch=main "$_cbr_dir"
  _cbr_tree=$(git --git-dir="$_cbr_dir" mktree </dev/null)
  _cbr_commit=$(git --git-dir="$_cbr_dir" -c user.name=check -c user.email=check@example.invalid \
    commit-tree -m seed "$_cbr_tree")
  git --git-dir="$_cbr_dir" update-ref HEAD "$_cbr_commit"
}

# Adds a commit to bare repository $1 whose tree is the one file $2 holding line $3.
_check_bare_commit() {
  _cbc_blob=$(printf '%s\n' "$3" | git --git-dir="$1" hash-object -w --stdin)
  _cbc_tree=$(printf '100644 blob %s\t%s\n' "$_cbc_blob" "$2" | git --git-dir="$1" mktree)
  _cbc_commit=$(git --git-dir="$1" -c user.name=check -c user.email=check@example.invalid \
    commit-tree -p HEAD -m "$2" "$_cbc_tree")
  git --git-dir="$1" update-ref HEAD "$_cbc_commit"
}

_run_install() {
  _ri_home="$1"
  _ri_label="$2"
  # Exported, not prefixed: the direct install.sh calls in a suite must inherit them.
  export AGENT_PLANS_DIR="$_ri_home/.claude/plans"
  HOME="$_ri_home" "$REPO_DIR/install.sh" >"$_ri_home/install.out" 2>"$_ri_home/install.err" || {
    echo "$_ri_label: install.sh exited non-zero:" >&2
    cat "$_ri_home/install.err" >&2
    exit 1
  }
}

_cih_check_link() {
  _cihl_target="$1"
  _cihl_path="$2"
  _cihl_dir="$3"
  if ! _as_link_ok "$REPO_DIR" "$_cihl_dir" "$_cihl_target" "$_cihl_path"; then
    _cihl_full=$(_as_link_dest "$_cihl_dir" "$_cihl_path")
    echo "Hermetic install check failed: symlink $_cihl_full does not point to $REPO_DIR/$_cihl_target" >&2
    exit 1
  fi
}

_cih_check_links() {
  _as_each_table_row "$REPO_DIR/links" _cih_check_link "$1"
}

_cib_check_unconfigured() {
  _run_install "$1" "Hermetic install check"
  if ! grep -qx 'skipped: plans clone (no plans-remote configured)' "$1/install.out" ||
    [ -e "$1/.claude/plans" ] || [ -e "$1/.config/agent-settings" ]; then
    echo "Hermetic install check failed: an unconfigured install must skip the plans clone:" >&2
    cat "$1/install.out" >&2
    exit 1
  fi
}

# The config repository is cloned first, so its plans-remote applies to the same run.
_cib_check_configured() {
  _check_bare_repo "$1/agent-plans.git"
  _check_bare_repo "$1/config.git"
  _check_bare_commit "$1/config.git" config "plans-remote $1/agent-plans.git"
  export AGENT_SETTINGS_CONFIG_REMOTE="$1/config.git"

  _run_install "$1" "Hermetic second install check"
  if [ ! -e "$1/.config/agent-settings/.git" ] || [ ! -e "$1/.claude/plans/.git" ]; then
    echo "Hermetic install check failed: the config and plans repos were not cloned:" >&2
    cat "$1/install.out" >&2
    exit 1
  fi
  _run_install "$1" "Hermetic third install check"
  if grep -q -e '^cloned: ' -e '^skipped: [a-z]* clone' "$1/install.out"; then
    echo "Hermetic install check failed: a repeated install did not leave the checkouts alone" >&2
    exit 1
  fi
  unset AGENT_SETTINGS_CONFIG_REMOTE
}

_cib_check_override() {
  _check_bare_repo "$1/override.git"
  rm -rf "$1/.claude/plans"
  export AGENT_PLANS_REMOTE="$1/override.git"
  _run_install "$1" "Hermetic plans override check"
  unset AGENT_PLANS_REMOTE
  if [ "$(git -C "$1/.claude/plans" remote get-url origin)" != "$1/override.git" ]; then
    echo "Hermetic install check failed: AGENT_PLANS_REMOTE did not override the config table" >&2
    exit 1
  fi
}

_check_install_basics() {
  _cib_dir="$1"
  mkdir -p "$_cib_dir/.claude/agents"
  printf 'user file\n' >"$_cib_dir/.claude/CLAUDE.md"

  _cib_check_unconfigured "$_cib_dir"
  for _cib_seeded in CLAUDE.md agents; do
    if ! find "$_cib_dir/.claude" -maxdepth 1 -name "$_cib_seeded.bak*" | grep -q .; then
      echo "Hermetic install check failed: pre-existing $_cib_seeded was not backed up" >&2
      exit 1
    fi
  done
  _cib_baks=$(_cih_count_backups "$_cib_dir")
  _cih_check_links "$_cib_dir"

  _cib_check_configured "$_cib_dir"
  _cib_check_override "$_cib_dir"

  if [ "$(_cih_count_backups "$_cib_dir")" != "$_cib_baks" ]; then
    echo "Hermetic install check failed: a repeated install run created additional backups" >&2
    exit 1
  fi
  _cih_check_links "$_cib_dir"
}

_cip_fail() {
  echo "Install prune check failed: $1" >&2
  cat "$2/install.out" "$2/install.err" >&2
  exit 1
}

# Adds four rows that `links` does not hold to the manifest in home $1, with their paths: a
# link into the checkout, a dangling one, a link pointing elsewhere, and a regular file.
_cip_seed_dropped() {
  mkdir -p "$1/.dropped" "$1/outside"
  ln -s "$REPO_DIR/skills" "$1/.dropped/live"
  ln -s "$REPO_DIR/build/GONE.md" "$1/.dropped/dangling"
  ln -s "$1/outside" "$1/.dropped/foreign"
  printf 'user file\n' >"$1/.dropped/file"
  printf '%s\n' 'skills .dropped/live' 'build/GONE.md .dropped/dangling' \
    'skills .dropped/foreign' 'skills .dropped/file' >>"$1/.claude/.agent-settings-links"
}

_cip_check_pruned() {
  if [ -L "$1/.dropped/live" ] || [ -L "$1/.dropped/dangling" ]; then
    _cip_fail "a dropped row's link into the checkout was kept" "$1"
  fi
  if [ ! -L "$1/.dropped/foreign" ] || [ ! -f "$1/.dropped/file" ]; then
    _cip_fail "a path install.sh does not own was removed" "$1"
  fi
  _cipp_pruned=$(grep '^pruned: ' "$1/install.out" || true)
  _cipp_want=$(printf 'pruned: %s\npruned: %s' "$1/.dropped/live" "$1/.dropped/dangling")
  if [ "$_cipp_pruned" != "$_cipp_want" ]; then
    _cip_fail "the pruned lines do not name exactly the two owned links" "$1"
  fi
}

_check_install_prune() {
  _cip_dir="$1"
  _cip_manifest="$_cip_dir/.claude/.agent-settings-links"
  _run_install "$_cip_dir" "Install prune setup"
  if ! cmp -s "$REPO_DIR/links" "$_cip_manifest"; then
    _cip_fail "the first install did not record links" "$_cip_dir"
  fi

  _cip_seed_dropped "$_cip_dir"
  _run_install "$_cip_dir" "Install prune check"
  _cip_check_pruned "$_cip_dir"
  if ! cmp -s "$REPO_DIR/links" "$_cip_manifest"; then
    _cip_fail "the manifest still holds dropped rows" "$_cip_dir"
  fi
  _cih_check_links "$_cip_dir"

  printf 'lonely\n' >>"$_cip_manifest"
  if HOME="$_cip_dir" "$REPO_DIR/install.sh" >"$_cip_dir/install.out" 2>"$_cip_dir/install.err"; then
    _cip_fail "a malformed manifest did not fail the install" "$_cip_dir"
  fi
  if ! grep -q "^cannot prune links: $_cip_manifest " "$_cip_dir/install.err" ||
    grep -q '^linked: ' "$_cip_dir/install.out"; then
    _cip_fail "a malformed manifest must stop the install before it links" "$_cip_dir"
  fi
}

_check_settings_merge() {
  _csm_dir="$1"
  _run_install "$_csm_dir" "Settings merge setup"
  _csm_file="$_csm_dir/.claude/settings.json"
  _csm_repo="$REPO_DIR/dot-claude/settings.json"

  if [ -L "$_csm_file" ] || ! jq -e . "$_csm_file" >/dev/null 2>&1; then
    echo "Settings merge check failed: $_csm_file is not a regular JSON file" >&2
    exit 1
  fi

  jq '.enabledPlugins = {"machine@local": true} | .cleanupPeriodDays = 1' "$_csm_file" >"$_csm_file.tmp"
  mv "$_csm_file.tmp" "$_csm_file"
  _run_install "$_csm_dir" "Settings merge check"
  if ! jq -e '.enabledPlugins["machine@local"] == true' "$_csm_file" >/dev/null; then
    echo "Settings merge check failed: a machine-only key was dropped" >&2
    exit 1
  fi
  if ! jq -e --slurpfile repo "$_csm_repo" '.cleanupPeriodDays == $repo[0].cleanupPeriodDays' "$_csm_file" >/dev/null; then
    echo "Settings merge check failed: the repo value did not win over a local one" >&2
    exit 1
  fi

  _csm_before=$(cksum <"$_csm_file")
  _run_install "$_csm_dir" "Settings merge idempotency"
  if [ "$(cksum <"$_csm_file")" != "$_csm_before" ]; then
    echo "Settings merge check failed: a second install changed the merged file" >&2
    exit 1
  fi

  rm -f "$_csm_file"
  ln -s "$_csm_repo" "$_csm_file"
  _run_install "$_csm_dir" "Settings merge legacy symlink"
  if [ -L "$_csm_file" ] || ! jq -e --slurpfile repo "$_csm_repo" '. == $repo[0]' "$_csm_file" >/dev/null; then
    echo "Settings merge check failed: a legacy symlink was not replaced by a copy of the repo file" >&2
    exit 1
  fi
}

_check_settings_mode() {
  _csmo_file="$1/.claude/settings.json"
  chmod 600 "$_csmo_file"
  _run_install "$1" "Settings mode check"
  if [ -z "$(find "$_csmo_file" -perm 600)" ]; then
    echo "Settings mode check failed: a 0600 settings.json did not stay 0600" >&2
    exit 1
  fi
  chmod 400 "$_csmo_file"
  _run_install "$1" "Settings mode check (read-only settings.json)"
}

_check_preflight() {
  _cpf_dir="$1"
  _cpf_bin="$_cpf_dir/bin"
  mkdir -p "$_cpf_bin" "$_cpf_dir/home"
  for _cpf_tool in git python3 ssh bwrap socat uname dirname mkdir ln mv rm cp cat date sed awk \
    grep tr cksum ls readlink basename sort head tail env wc; do
    _cpf_path=$(command -v "$_cpf_tool" || true)
    [ -z "$_cpf_path" ] || ln -s "$_cpf_path" "$_cpf_bin/$_cpf_tool"
  done
  if PATH="$_cpf_bin" HOME="$_cpf_dir/home" "$REPO_DIR/install.sh" >/dev/null 2>"$_cpf_dir/err"; then
    echo "Preflight check failed: install.sh succeeded without jq" >&2
    exit 1
  fi
  if ! grep -q 'missing required tools: jq' "$_cpf_dir/err"; then
    echo "Preflight check failed: stderr does not name jq: $(cat "$_cpf_dir/err")" >&2
    exit 1
  fi
  if [ -n "$(find "$_cpf_dir/home" -type l)" ]; then
    echo "Preflight check failed: install.sh created links before failing" >&2
    exit 1
  fi
}

_check_antigravity_entry() {
  _cae_dir="$1"
  jq -e --arg funes "$_cae_dir/.local/bin/funes" \
    '.mcpServers.funes.command == $funes and .mcpServers.funes.args == ["mcp"]' \
    "$_cae_dir/.gemini/config/mcp_config.json" >/dev/null
}

_check_antigravity_mcp() {
  _cam_dir="$1"
  _cam_file="$_cam_dir/.gemini/config/mcp_config.json"
  mkdir -p "$_cam_dir/.gemini/config" "$_cam_dir/.local/bin"
  printf '#!/bin/sh\n' >"$_cam_dir/.local/bin/funes"
  chmod +x "$_cam_dir/.local/bin/funes"
  _run_install "$_cam_dir" "Antigravity MCP check"
  if ! _check_antigravity_entry "$_cam_dir"; then
    echo "Antigravity MCP check failed: unexpected funes entry in mcp_config.json" >&2
    exit 1
  fi

  printf '{"mcpServers":{"funes":{"command":"%s/missing","args":["x"],"env":{"K":"v"}}}}\n' "$_cam_dir" \
    >"$_cam_file"
  _run_install "$_cam_dir" "Antigravity MCP missing command"
  if ! _check_antigravity_entry "$_cam_dir"; then
    echo "Antigravity MCP check failed: an entry with a missing command was not replaced" >&2
    exit 1
  fi
  if [ "$(jq -r '.mcpServers.funes.env.K' "$_cam_file")" != v ]; then
    echo "Antigravity MCP check failed: replacing an entry dropped its env" >&2
    exit 1
  fi

  printf '{"mcpServers":{"funes":{"command":"sh","args":["keep"]}}}\n' >"$_cam_file"
  _run_install "$_cam_dir" "Antigravity MCP resolvable command"
  if [ "$(jq -c '.mcpServers.funes.args' "$_cam_file")" != '["keep"]' ]; then
    echo "Antigravity MCP check failed: an entry with a resolvable command was rewritten" >&2
    exit 1
  fi

  printf 'not json\n' >"$_cam_file"
  if HOME="$_cam_dir" "$REPO_DIR/install.sh" >/dev/null 2>&1; then
    echo "Antigravity MCP check failed: invalid JSON in mcp_config.json did not fail" >&2
    exit 1
  fi

  # Unreadable file must fail cleanly without truncating its contents.
  if [ "$(id -u)" -ne 0 ]; then
    printf '{"keep":true}\n' >"$_cam_file"
    chmod 000 "$_cam_file"
    if HOME="$_cam_dir" "$REPO_DIR/install.sh" >/dev/null 2>&1; then
      chmod 600 "$_cam_file"
      echo "Antigravity MCP check failed: unreadable mcp_config.json did not fail" >&2
      exit 1
    fi
    chmod 600 "$_cam_file"
    if [ "$(cat "$_cam_file")" != '{"keep":true}' ]; then
      echo "Antigravity MCP check failed: unreadable mcp_config.json was modified or truncated" >&2
      exit 1
    fi
  fi
}

_cfh_warned() {
  grep -q 'funes is not added to Claude Code' "$1/install.err"
}

_cfh_fail() {
  echo "funes hint check failed: $1" >&2
  exit 1
}

_check_funes_hint() {
  _cfh_dir="$1"
  _cfh_settings="$_cfh_dir/.claude/settings.json"
  _run_install "$_cfh_dir" "funes hint, no funes"
  if _cfh_warned "$_cfh_dir"; then
    _cfh_fail "warned without a funes binary"
  fi

  mkdir -p "$_cfh_dir/.local/bin"
  printf '#!/bin/sh\n' >"$_cfh_dir/.local/bin/funes"
  chmod +x "$_cfh_dir/.local/bin/funes"
  rm -f "$_cfh_settings"
  _run_install "$_cfh_dir" "funes hint, no settings.json"
  if ! _cfh_warned "$_cfh_dir"; then
    _cfh_fail "no warning with funes installed and no settings.json"
  fi
  _run_install "$_cfh_dir" "funes hint, plugin not enabled"
  if ! _cfh_warned "$_cfh_dir"; then
    _cfh_fail "no warning with funes installed and the plugin not enabled"
  fi

  printf '{"enabledPlugins":{"funes@huggingface":true}}\n' >"$_cfh_settings"
  _run_install "$_cfh_dir" "funes hint, plugin enabled"
  if _cfh_warned "$_cfh_dir"; then
    _cfh_fail "warned with the plugin enabled"
  fi
  if ! jq -e '.enabledPlugins["funes@huggingface"] == true' "$_cfh_settings" >/dev/null; then
    _cfh_fail "the settings merge dropped enabledPlugins"
  fi
}

_check_antigravity_hooks() {
  _cah_dir="$1"
  _cah_file="$_cah_dir/.gemini/config/hooks.json"
  mkdir -p "$_cah_dir/.gemini/config" "$_cah_dir/.local/bin"
  printf '#!/bin/sh\n' >"$_cah_dir/.local/bin/pentimento"
  chmod +x "$_cah_dir/.local/bin/pentimento"

  _run_install "$_cah_dir" "Antigravity hooks check"
  _cah_cmd="\"$_cah_dir/.local/bin/pentimento\" hook"
  _cah_stop_cmd="\"$REPO_DIR/bin/antigravity-stop-plan.sh\""
  _cah_matcher='write_file|edit_file|write_to_file|.*replace_file_content'
  jq -e --arg cmd "$_cah_cmd" --arg stop_cmd "$_cah_stop_cmd" --arg matcher "$_cah_matcher" \
    '.pentimento.PostToolUse[0].matcher == $matcher and .pentimento.PostToolUse[0].hooks[0] == {type: "command", command: $cmd} and .pentimento.Stop[0] == {type: "command", command: $stop_cmd}' \
    "$_cah_file" >/dev/null || {
    echo "Antigravity hooks check failed: unexpected pentimento entry in hooks.json" >&2
    exit 1
  }

  printf '{"other":{"Stop":[]}}\n' >"$_cah_file"
  _run_install "$_cah_dir" "Antigravity hooks merge"
  jq -e --arg cmd "$_cah_cmd" \
    '.other.Stop == [] and .pentimento.PostToolUse[0].hooks[0].command == $cmd' \
    "$_cah_file" >/dev/null || {
    echo "Antigravity hooks check failed: merge dropped unrelated hook or missed pentimento" >&2
    exit 1
  }

  _cah_before=$(cksum <"$_cah_file")
  _run_install "$_cah_dir" "Antigravity hooks idempotency"
  if [ "$(cksum <"$_cah_file")" != "$_cah_before" ]; then
    echo "Antigravity hooks check failed: second install modified hooks.json" >&2
    exit 1
  fi

  printf 'not json\n' >"$_cah_file"
  if HOME="$_cah_dir" "$REPO_DIR/install.sh" >/dev/null 2>&1; then
    echo "Antigravity hooks check failed: invalid JSON in hooks.json did not fail" >&2
    exit 1
  fi
}

_cash_run() {
  _cashr_home="$1"
  _cashr_tmp="$2"
  _cashr_payload="$3"
  printf '%s' "$_cashr_payload" |
    HOME="$_cashr_home" TMPDIR="$_cashr_tmp" AGENT_PLANS_DIR="$_cashr_home/.claude/plans" \
    "$REPO_DIR/bin/antigravity-stop-plan.sh"
}

_cash_setup() {
  _cashs_dir="$1"
  _cashs_art="$_cashs_dir/brain/conv-1"
  _cashs_child="$_cashs_art/child-plan.md"
  mkdir -p "$_cashs_dir/.claude" "$_cashs_dir/.local/bin" "$_cashs_dir/tmp" "$_cashs_art"

  printf '# Parent\n' >"$_cashs_dir/parent-plan.md"
  touch -t 202611200000 "$_cashs_dir/parent-plan.md"
  printf '# Child\n' >"$_cashs_child"
  printf '{}\n' >"${_cashs_child}.metadata.json"
  printf '# Task\n' >"$_cashs_art/task.md"
  printf '{}\n' >"$_cashs_art/task.md.metadata.json"
  printf '# Stray\n' >"$_cashs_art/stray.md"

  cat >"$_cashs_dir/.local/bin/pentimento" <<STUB
#!/bin/sh
set -eu
case "\$1" in
  backfill)
    printf '%s\n' "\$*" >>"$_cashs_dir/backfill.log"
    ;;
  list)
    printf '[{"id":"child-plan","status":"complete","parent":"parent-plan","started":"2026-11-25T12:00:00Z","path":"%s"},{"id":"parent-plan","status":"partial","parent":null,"started":"2026-11-20T00:00:00Z","path":"%s"}]\n' \
      "$_cashs_child" "$_cashs_dir/parent-plan.md"
    ;;
esac
STUB
  chmod +x "$_cashs_dir/.local/bin/pentimento"
}

_cash_skips() {
  _cashk_dir="$1"
  _cashk_tmp="$_cashk_dir/tmp"
  _cashk_art="$_cashk_dir/brain/conv-1"
  _cashk_log="$_cashk_dir/backfill.log"

  # Non-NO_TOOL_CALL or non-idle skips backfill and returns {}.
  _cashk_out=$(_cash_run "$_cashk_dir" "$_cashk_tmp" \
    "$(jq -n --arg dir "$_cashk_art" '{terminationReason: "ERROR", fullyIdle: true, continuationActive: false, conversationId: "c1", artifactDirectoryPath: $dir}')")
  if [ "$_cashk_out" != "{}" ] || [ -s "$_cashk_log" ]; then
    echo "Antigravity Stop hook check failed: ERROR termination should emit {} without backfill, got: $_cashk_out" >&2
    exit 1
  fi

  _cashk_out=$(_cash_run "$_cashk_dir" "$_cashk_tmp" \
    "$(jq -n --arg dir "$_cashk_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: false, continuationActive: false, conversationId: "c1", artifactDirectoryPath: $dir}')")
  if [ "$_cashk_out" != "{}" ] || [ -s "$_cashk_log" ]; then
    echo "Antigravity Stop hook check failed: non-idle should emit {} without backfill, got: $_cashk_out" >&2
    exit 1
  fi

  # Sidecar-less and excluded files only -> {} and no backfill.
  _cashk_only_stray="$_cashk_dir/brain/conv-stray"
  mkdir -p "$_cashk_only_stray"
  printf '# Task\n' >"$_cashk_only_stray/task.md"
  printf '{}\n' >"$_cashk_only_stray/task.md.metadata.json"
  printf '# Walkthrough\n' >"$_cashk_only_stray/walkthrough.md"
  printf '{}\n' >"$_cashk_only_stray/walkthrough.md.metadata.json"
  printf '# Stray\n' >"$_cashk_only_stray/stray.md"
  _cashk_out=$(_cash_run "$_cashk_dir" "$_cashk_tmp" \
    "$(jq -n --arg dir "$_cashk_only_stray" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, continuationActive: false, conversationId: "c-stray", artifactDirectoryPath: $dir}')")
  if [ "$_cashk_out" != "{}" ] || [ -s "$_cashk_log" ]; then
    echo "Antigravity Stop hook check failed: stray/excluded files should emit {} without backfill, got: $_cashk_out" >&2
    exit 1
  fi
}

_cash_nudge() {
  _cashn_dir="$1"
  _cashn_tmp="$_cashn_dir/tmp"
  _cashn_art="$_cashn_dir/brain/conv-1"
  _cashn_child="$_cashn_art/child-plan.md"

  # Completed child with older parent mtime -> backfill runs and nudges once.
  _cashn_payload=$(jq -n --arg dir "$_cashn_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, continuationActive: false, conversationId: "c1", artifactDirectoryPath: $dir}')
  _cashn_out=$(_cash_run "$_cashn_dir" "$_cashn_tmp" "$_cashn_payload")
  printf '%s' "$_cashn_out" | jq -e '.decision == "continue" and (.reason | contains("child-plan")) and (.reason | contains("parent-plan"))' >/dev/null || {
    echo "Antigravity Stop hook check failed: expected continue nudge for un-updated parent, got: $_cashn_out" >&2
    exit 1
  }
  grep -q -- "backfill --quiet --only $_cashn_child" "$_cashn_dir/backfill.log" || {
    echo "Antigravity Stop hook check failed: backfill was not called for $_cashn_child" >&2
    exit 1
  }

  # The temp HOME configures no plans repository, so the started sync logs that.
  _csp_await_log "$_cashn_dir/.claude/plans-sync.log" "no plans repository configured"

  # Second identical call must not repeat the nudge.
  _cashn_out=$(_cash_run "$_cashn_dir" "$_cashn_tmp" "$_cashn_payload")
  if [ "$_cashn_out" != "{}" ]; then
    echo "Antigravity Stop hook check failed: repeat call should emit {}, got: $_cashn_out" >&2
    exit 1
  fi
}

_cash_no_nudge() {
  _cashp_dir="$1"
  _cashp_tmp="$_cashp_dir/tmp"
  _cashp_art="$_cashp_dir/brain/conv-1"

  # continuationActive: true suppresses nudge even on a fresh conversationId.
  _cashp_out=$(_cash_run "$_cashp_dir" "$_cashp_tmp" \
    "$(jq -n --arg dir "$_cashp_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, continuationActive: true, conversationId: "c2", artifactDirectoryPath: $dir}')")
  if [ "$_cashp_out" != "{}" ]; then
    echo "Antigravity Stop hook check failed: continuationActive=true should emit {}, got: $_cashp_out" >&2
    exit 1
  fi

  # Parent mtime newer than child.started -> {} on fresh conversationId.
  touch -t 202611252000 "$_cashp_dir/parent-plan.md"
  _cashp_out=$(_cash_run "$_cashp_dir" "$_cashp_tmp" \
    "$(jq -n --arg dir "$_cashp_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, continuationActive: false, conversationId: "c3", artifactDirectoryPath: $dir}')")
  if [ "$_cashp_out" != "{}" ]; then
    echo "Antigravity Stop hook check failed: updated parent should emit {}, got: $_cashp_out" >&2
    exit 1
  fi
}

_cash_absent_field() {
  _casha_dir="$1"
  _casha_art="$_casha_dir/brain/conv-1"
  _casha_log="$_casha_dir/backfill.log"

  # An absent field must not shift the later ones: the run still backfills and syncs.
  : >"$_casha_log"
  rm -f "$_casha_dir/.claude/plans-sync.log"
  _casha_out=$(_cash_run "$_casha_dir" "$_casha_dir/tmp" \
    "$(jq -n --arg dir "$_casha_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, conversationId: "c4", artifactDirectoryPath: $dir}')")
  grep -q -- "backfill --quiet --only $_casha_art/child-plan.md" "$_casha_log" || {
    echo "Antigravity Stop hook check failed: a payload without continuationActive was not backfilled, got: $_casha_out" >&2
    exit 1
  }
  _csp_await_log "$_casha_dir/.claude/plans-sync.log" "no plans repository configured"
}

_cash_no_binary() {
  _cashb_dir="$1"
  _cashb_art="$_cashb_dir/brain/conv-1"

  # Missing pentimento binary -> {} and exit 0.
  rm -f "$_cashb_dir/.local/bin/pentimento"
  _cashb_out=$(_cash_run "$_cashb_dir" "$_cashb_dir/tmp" \
    "$(jq -n --arg dir "$_cashb_art" '{terminationReason: "NO_TOOL_CALL", fullyIdle: true, continuationActive: false, conversationId: "c1", artifactDirectoryPath: $dir}')")
  if [ "$_cashb_out" != "{}" ]; then
    echo "Antigravity Stop hook check failed: missing pentimento should emit {}, got: $_cashb_out" >&2
    exit 1
  fi
}

_check_antigravity_stop_hook() {
  _cash_setup "$1"
  _cash_skips "$1"
  _cash_nudge "$1"
  _cash_no_nudge "$1"
  _cash_absent_field "$1"
  _cash_no_binary "$1"
}

# Call inside a subshell, so the identity does not reach later suites.
_check_git_identity() {
  export GIT_CONFIG_GLOBAL="$1/.gitconfig"
  printf '[user]\n\tname = check\n\temail = check@example.invalid\n' >"$GIT_CONFIG_GLOBAL"
}

_csp_setup() {
  mkdir -p "$CSP_DIR/.local/bin"
  cat >"$CSP_DIR/.local/bin/pentimento" <<'STUB'
#!/bin/sh
set -eu
[ "$1" != backfill ] || echo "stub backfill"
[ "$1" = archive ] || exit 0
mkdir -p "$AGENT_PLANS_DIR/antigravity"
printf 'plan\n' >"$AGENT_PLANS_DIR/antigravity/${STUB_PLAN:-first}.md"
[ "${STUB_PLAN:-}" != terminate ] || kill -s TERM "$PPID"
echo "stub output"
exit "${STUB_EXIT:-0}"
STUB
  chmod +x "$CSP_DIR/.local/bin/pentimento"
  _check_bare_repo "$CSP_DIR/remote.git"
  git clone --quiet "$CSP_DIR/remote.git" "$CSP_DIR/plans"
}

# Args: $1=plans_dir, $2=stub plan name, $3=stub exit; returns the script's exit code.
_csp_run() {
  _cspr_rc=0
  HOME="$CSP_DIR" AGENT_PLANS_DIR="$1" STUB_PLAN="${2:-}" STUB_EXIT="${3:-}" \
    "$REPO_DIR/dot-claude/hooks/sync-plans.sh" >"$CSP_DIR/sync.out" 2>"$CSP_DIR/sync.err" || _cspr_rc=$?
  return "$_cspr_rc"
}

# Asserts the last run printed one outcome line and nothing else: on stdout after
# success, on stderr marked "error: " after failure. $4 is a glob.
_csp_assert() {
  _cspa_case="$1"
  _cspa_rc="$2"
  _cspa_want_rc="$3"
  _cspa_want="$4"
  _cspa_line="$CSP_DIR/sync.out"
  _cspa_silent="$CSP_DIR/sync.err"
  _cspa_marker=""
  if [ "$_cspa_want_rc" -ne 0 ]; then
    _cspa_line="$CSP_DIR/sync.err"
    _cspa_silent="$CSP_DIR/sync.out"
    _cspa_marker="error: "
  fi
  _cspa_got=no
  # shellcheck disable=SC2254 # $_cspa_want is a pattern
  case "$(cat "$_cspa_line")" in
    [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T*Z" sync-plans: $_cspa_marker"$_cspa_want) _cspa_got=yes ;;
  esac
  if [ "$_cspa_rc" -ne "$_cspa_want_rc" ] || [ "$_cspa_got" != yes ] || [ -s "$_cspa_silent" ] ||
    [ "$(wc -l <"$_cspa_line" | tr -d ' ')" != 1 ]; then
    echo "sync-plans.sh test failed ($_cspa_case): expected exit $_cspa_want_rc and '$_cspa_want', got exit $_cspa_rc:" >&2
    cat "$CSP_DIR/sync.out" "$CSP_DIR/sync.err" >&2
    exit 1
  fi
}

_csp_expect() {
  _cspe_rc=0
  _csp_run "$CSP_DIR/plans" "${4:-}" "${5:-}" || _cspe_rc=$?
  _csp_assert "$1" "$_cspe_rc" "$2" "$3"
}

# Asserts a run exits 1 with $3 and commits nothing in the repository holding $2.
_csp_expect_refused() {
  _cspf_case="$1"
  _cspf_plans="$2"
  _cspf_want="$3"
  _cspf_head=$(git -C "$_cspf_plans" rev-parse HEAD)
  _cspf_rc=0
  _csp_run "$_cspf_plans" blocked || _cspf_rc=$?
  if [ "$(git -C "$_cspf_plans" rev-parse HEAD)" != "$_cspf_head" ]; then
    echo "sync-plans.sh test failed ($_cspf_case): the refused run committed" >&2
    exit 1
  fi
  _csp_assert "$_cspf_case" "$_cspf_rc" 1 "$_cspf_want"
}

_csp_expect_pushed() {
  if ! git --git-dir="$CSP_DIR/remote.git" cat-file -e "HEAD:$1"; then
    echo "sync-plans.sh test failed: the remote lacks $1" >&2
    exit 1
  fi
}

_csp_check_commit_push() {
  _csp_expect "first run" 0 "committed *, pushed"
  _csp_expect_pushed antigravity/first.md
  _cspc_head=$(git --git-dir="$CSP_DIR/remote.git" rev-parse --short HEAD)
  if ! grep -q "committed $_cspc_head, pushed" "$CSP_DIR/sync.out"; then
    echo "sync-plans.sh test failed: the logged hash is not the remote head $_cspc_head" >&2
    exit 1
  fi

  _csp_expect "second run" 0 "no changes"
  if [ "$(git --git-dir="$CSP_DIR/remote.git" rev-parse --short HEAD)" != "$_cspc_head" ]; then
    echo "sync-plans.sh test failed: the second run made a commit" >&2
    exit 1
  fi

  _csp_expect "failing archive" 1 "pentimento archive failed*committed *, pushed*" second 1
  _csp_expect_pushed antigravity/second.md
}

_csp_check_pull() {
  git clone --quiet "$CSP_DIR/remote.git" "$CSP_DIR/other"
  printf 'plan\n' >"$CSP_DIR/other/remote.md"
  git -C "$CSP_DIR/other" add remote.md
  git -C "$CSP_DIR/other" commit --quiet -m remote
  git -C "$CSP_DIR/other" push --quiet
  _csp_expect "pull without local commits" 0 "no changes"
  if [ ! -f "$CSP_DIR/plans/remote.md" ]; then
    echo "sync-plans.sh test failed: the other clone's commit was not pulled" >&2
    exit 1
  fi
}

_csp_check_unconfigured() {
  mkdir "$CSP_DIR/unconfigured"
  _cspu_rc=0
  _csp_run "$CSP_DIR/unconfigured" || _cspu_rc=$?
  _csp_assert "no plans repository configured" "$_cspu_rc" 0 "no plans repository configured; skipped"
}

_csp_check_non_repo() {
  mkdir "$CSP_DIR/plain"
  _cspn_rc=0
  _csp_run "$CSP_DIR/plain" || _cspn_rc=$?
  _csp_assert "non-repo plans dir" "$_cspn_rc" 1 "*is not a git repository*"
}

_csp_check_nested() {
  git init --quiet "$CSP_DIR/outer"
  git -C "$CSP_DIR/outer" commit --quiet --allow-empty -m seed
  mkdir "$CSP_DIR/outer/plans"
  _csp_expect_refused "nested plans dir" "$CSP_DIR/outer/plans" "*is not a git repository*"
  if ! git -C "$CSP_DIR/outer" diff --cached --quiet; then
    echo "sync-plans.sh test failed: the enclosing repository was staged" >&2
    exit 1
  fi
}

_csp_check_rebase() {
  git -C "$CSP_DIR/plans" commit --quiet --allow-empty -m local
  if git -C "$CSP_DIR/plans" rebase --quiet --exec false HEAD~1 >/dev/null 2>&1; then
    echo "sync-plans.sh test setup failed: the rebase did not stop" >&2
    exit 1
  fi
  _csp_expect_refused "rebase in progress" "$CSP_DIR/plans" "*resolve it by hand*"
  git -C "$CSP_DIR/plans" rebase --abort
}

_csp_check_merge() {
  git -C "$CSP_DIR/plans" switch --quiet -c side
  git -C "$CSP_DIR/plans" commit --quiet --allow-empty -m side
  git -C "$CSP_DIR/plans" switch --quiet -
  if ! git -C "$CSP_DIR/plans" merge --quiet --no-ff --no-commit side >/dev/null 2>&1; then
    echo "sync-plans.sh test setup failed: the merge did not stop cleanly" >&2
    exit 1
  fi
  _csp_expect_refused "merge in progress" "$CSP_DIR/plans" "*resolve it by hand*"
  git -C "$CSP_DIR/plans" merge --abort
}

_csp_check_unmerged() {
  printf 'base\n' >"$CSP_DIR/plans/conflict.md"
  git -C "$CSP_DIR/plans" add conflict.md
  git -C "$CSP_DIR/plans" commit --quiet -m base
  printf 'stashed\n' >"$CSP_DIR/plans/conflict.md"
  git -C "$CSP_DIR/plans" stash push --quiet
  printf 'committed\n' >"$CSP_DIR/plans/conflict.md"
  git -C "$CSP_DIR/plans" commit --quiet -a -m committed
  if git -C "$CSP_DIR/plans" stash pop --quiet >/dev/null 2>&1; then
    echo "sync-plans.sh test setup failed: the stash pop did not conflict" >&2
    exit 1
  fi
  _csp_expect_refused "unmerged paths" "$CSP_DIR/plans" "*resolve it by hand*"
  git -C "$CSP_DIR/plans" reset --quiet --hard
  git -C "$CSP_DIR/plans" stash drop --quiet
}

_csp_check_concurrent_write() {
  _csp_expect "settle" 0 "*"
  printf '[rebase]\n\tautoStash = true\n' >>"$CSP_DIR/.gitconfig"
  printf '#!/bin/sh\necho late >>remote.md\n' >"$CSP_DIR/plans/.git/hooks/post-commit"
  chmod +x "$CSP_DIR/plans/.git/hooks/post-commit"
  _cspw_rc=0
  _csp_run "$CSP_DIR/plans" late || _cspw_rc=$?
  rm "$CSP_DIR/plans/.git/hooks/post-commit"
  if [ "$_cspw_rc" -ne 1 ] || ! grep -q 'sync-plans: error: git pull failed' "$CSP_DIR/sync.err" ||
    [ -n "$(git -C "$CSP_DIR/plans" stash list)" ]; then
    echo "sync-plans.sh test failed: a write during the sync must fail the pull without a stash" >&2
    cat "$CSP_DIR/sync.out" "$CSP_DIR/sync.err" >&2
    exit 1
  fi
  _csp_expect "run after a concurrent write" 0 "committed *, pushed"
}

_csp_check_lock() {
  _cspl_lock="$CSP_DIR/plans/.git/sync-plans.lock"
  _cspl_head=$(git -C "$CSP_DIR/plans" rev-parse HEAD)
  printf '%s\n' "$$" >"$_cspl_lock"
  _csp_expect "held lock" 0 "note: another sync is running; skipped" locked
  if [ "$(git -C "$CSP_DIR/plans" rev-parse HEAD)" != "$_cspl_head" ] || [ ! -f "$_cspl_lock" ]; then
    echo "sync-plans.sh test failed: a skipped run committed or removed the lock" >&2
    exit 1
  fi
  printf '%s\n' "$$" >"$_cspl_lock"
  touch -t 202001010000 "$_cspl_lock"
  _csp_expect "aged lock" 0 "committed *, pushed" aged
  if [ -e "$_cspl_lock" ]; then
    echo "sync-plans.sh test failed: the lock outlived its run" >&2
    exit 1
  fi
  sh -c 'echo $$' >"$_cspl_lock"
  _csp_expect "stale lock" 0 "committed *, pushed" unlocked
  if [ -e "$_cspl_lock" ]; then
    echo "sync-plans.sh test failed: the lock outlived its run" >&2
    exit 1
  fi
}

# Asserts a run of plans dir $2 with stub plan $3 fails and logs an error line.
_csp_expect_logged() {
  _cspg2_rc=0
  _csp_run "$2" "$3" || _cspg2_rc=$?
  if [ "$_cspg2_rc" -eq 0 ] || ! grep -q ' sync-plans: error: sync exited ' "$CSP_DIR/sync.err"; then
    echo "sync-plans.sh test failed ($1): expected a failure with a logged error, got exit $_cspg2_rc:" >&2
    cat "$CSP_DIR/sync.out" "$CSP_DIR/sync.err" >&2
    exit 1
  fi
}

# Failures that no step reports.
_csp_check_unreported_failure() {
  mkdir "$CSP_DIR/gitfile"
  printf 'gitdir: %s\n' "$CSP_DIR/plans/.git" >"$CSP_DIR/gitfile/.git"
  _csp_expect_logged "unwritable lock" "$CSP_DIR/gitfile" blocked
  _csp_expect_logged "terminated run" "$CSP_DIR/plans" terminate
  if [ -e "$CSP_DIR/plans/.git/sync-plans.lock" ]; then
    echo "sync-plans.sh test failed: the lock outlived a terminated run" >&2
    exit 1
  fi
}

# The hook logs from a background process.
_csp_await_log() {
  _cspg_tries=0
  until grep -q "sync-plans: $2" "$1" 2>/dev/null; do
    _cspg_tries=$((_cspg_tries + 1))
    if [ "$_cspg_tries" -gt 100 ]; then
      echo "sync-plans.sh test failed: no '$2' line in $1" >&2
      exit 1
    fi
    sleep 0.1
  done
}

_csp_check_session_end() {
  mkdir -p "$CSP_DIR/.claude"
  ln -s "$REPO_DIR/dot-claude/hooks" "$CSP_DIR/.claude/hooks"
  _csps_cmd=$(jq -r '.hooks.SessionEnd[].hooks[].command | select(contains("session-end.sh"))' \
    "$REPO_DIR/dot-claude/settings.json")
  HOME="$CSP_DIR" AGENT_PLANS_DIR="$CSP_DIR/plans" STUB_PLAN=session-end sh -c "$_csps_cmd"
  _csp_await_log "$CSP_DIR/.claude/plans-sync.log" "committed .*, pushed"
  if ! grep -q 'stub backfill' "$CSP_DIR/.claude/pentimento-backfill.log"; then
    echo "sync-plans.sh test failed: the SessionEnd hook did not run the backfill" >&2
    exit 1
  fi
}

_check_sync_plans() (
  readonly CSP_DIR="$1"
  _check_git_identity "$CSP_DIR"
  _csp_setup
  _csp_check_commit_push
  _csp_check_pull
  _csp_check_unconfigured
  _check_config_row "$CSP_DIR" plans-remote "$CSP_DIR/remote.git"
  _csp_check_non_repo
  _csp_check_nested
  _csp_check_rebase
  _csp_check_merge
  _csp_check_unmerged
  _csp_check_concurrent_write
  _csp_check_lock
  _csp_check_unreported_failure
  _csp_check_session_end
)

# A mini repository holding the real hook and helpers, cloned twice from a bare remote. Its
# install.sh stub counts runs in $HOME/install-marker and fails while $HOME/install-fail exists.
_css_setup() {
  mkdir -p "$CSS_DIR/seed/dot-claude/hooks" "$CSS_DIR/seed/bin/lib"
  cp "$REPO_DIR/dot-claude/hooks/sync-settings.sh" "$CSS_DIR/seed/dot-claude/hooks/"
  cp "$REPO_DIR/bin/lib/common.sh" "$CSS_DIR/seed/bin/lib/"
  cat >"$CSS_DIR/seed/install.sh" <<'STUB'
#!/bin/sh
printf 'x\n' >>"$HOME/install-marker"
if [ ! -e "$(dirname "$0")/.git/sync-settings.lock" ]; then
  echo "stub install ran without the lock"
  exit 1
fi
if [ -e "$HOME/install-fail" ]; then
  echo "stub install failed"
  exit 1
fi
echo "stub install ran"
STUB
  chmod +x "$CSS_DIR/seed/install.sh" "$CSS_DIR/seed/dot-claude/hooks/sync-settings.sh"
  git init --quiet -b main "$CSS_DIR/seed"
  git -C "$CSS_DIR/seed" add -A
  git -C "$CSS_DIR/seed" commit --quiet -m seed
  git clone --quiet --bare "$CSS_DIR/seed" "$CSS_DIR/remote.git"
  for _css_machine in a b; do
    git clone --quiet "$CSS_DIR/remote.git" "$CSS_DIR/$_css_machine"
    mkdir -p "$CSS_DIR/home-$_css_machine/.claude"
  done
}

# Pushes a new commit to the remote from clone b.
_css_remote_commit() {
  printf '%s\n' "$1" >"$CSS_DIR/b/$1"
  git -C "$CSS_DIR/b" add -A
  git -C "$CSS_DIR/b" commit --quiet -m "$1"
  git -C "$CSS_DIR/b" push --quiet origin main
}

# Args: $1=machine, $2=AGENT_SETTINGS_DIR override; appends to the machine's log as the
# SessionStart entry does and returns the hook's exit code.
_css_run() {
  _cssr_rc=0
  _cssr_home="$CSS_DIR/home-$1"
  HOME="$_cssr_home" AGENT_SETTINGS_DIR="${2:-}" \
    "$CSS_DIR/$1/dot-claude/hooks/sync-settings.sh" >"$CSS_DIR/sync.log" 2>&1 || _cssr_rc=$?
  cat "$CSS_DIR/sync.log" >>"$_cssr_home/.claude/settings-sync.log"
  return "$_cssr_rc"
}

# Asserts a run of machine $2 exits $3 and its last line matches glob $4.
_css_expect() {
  _csse_rc=0
  _css_run "$2" "${5:-}" || _csse_rc=$?
  _csse_last=$(tail -n 1 "$CSS_DIR/sync.log")
  # shellcheck disable=SC2254
  case "$_csse_last" in
    *" sync-settings: "$4) [ "$_csse_rc" -eq "$3" ] && return 0 ;;
  esac
  echo "sync-settings.sh test failed ($1): wanted exit $3 and '$4', got exit $_csse_rc:" >&2
  cat "$CSS_DIR/sync.log" >&2
  exit 1
}

_css_expect_installs() {
  _csse2_have=0
  if [ -e "$CSS_DIR/home-a/install-marker" ]; then
    _csse2_have=$(wc -l <"$CSS_DIR/home-a/install-marker")
  fi
  if [ "$_csse2_have" -ne "$2" ]; then
    echo "sync-settings.sh test failed ($1): install.sh ran $_csse2_have times, wanted $2" >&2
    exit 1
  fi
}

_css_check_pull() {
  _css_remote_commit one
  _cssp_old=$(git -C "$CSS_DIR/a" rev-parse --short HEAD)
  _cssp_new=$(git -C "$CSS_DIR/b" rev-parse --short HEAD)
  _css_expect "pull" a 0 "pulled $_cssp_old..$_cssp_new, installed"
  _css_expect_installs "pull" 1
  _css_expect "up to date" a 0 "up to date"
  _css_expect_installs "up to date" 1
}

_css_check_skips() {
  _css_remote_commit two
  printf 'dirty\n' >>"$CSS_DIR/a/one"
  _css_expect "dirty tree" a 0 "note: skipped (uncommitted changes)"
  git -C "$CSS_DIR/a" checkout --quiet -- one
  git -C "$CSS_DIR/a" checkout --quiet -b topic
  _css_expect "branch" a 0 "note: skipped (on topic, not main)"
  git -C "$CSS_DIR/a" checkout --quiet main
  _css_expect "not a checkout" a 0 "note: skipped (*is not a git checkout)" "$CSS_DIR/plain"
  _css_expect_installs "skips" 1
}

_css_check_lock() {
  _cssl_lock="$(git -C "$CSS_DIR/a" rev-parse --absolute-git-dir)/sync-settings.lock"
  printf '%s\n' "$$" >"$_cssl_lock"
  _css_expect "held lock" a 0 "note: another sync is running; skipped"
  rm -f "$_cssl_lock"
}

_css_check_diverged() {
  printf 'local\n' >"$CSS_DIR/a/local"
  git -C "$CSS_DIR/a" add -A
  git -C "$CSS_DIR/a" commit --quiet -m local
  _css_expect "diverged" a 1 "error: *"
  git -C "$CSS_DIR/a" reset --quiet --hard origin/main
}

# The error line follows the install output.
_css_check_install_failure() {
  _css_remote_commit three
  : >"$CSS_DIR/home-a/install-fail"
  _css_expect "failing install" a 1 "error: install.sh failed*"
  if ! tail -n 2 "$CSS_DIR/sync.log" | head -n 1 | grep -q 'stub install failed'; then
    echo "sync-settings.sh test failed: install output does not precede the error:" >&2
    cat "$CSS_DIR/sync.log" >&2
    exit 1
  fi
  rm -f "$CSS_DIR/home-a/install-fail"
}

# Reads home-a's log, which now ends in the failing install's error.
_css_check_warning() {
  ln -s "$REPO_DIR/dot-claude/hooks" "$CSS_DIR/home-a/.claude/hooks"
  _check_session_start_hook "$CSS_DIR/home-a" check-sync.sh "failed settings sync" \
    "settings sync failed: "
  _css_expect "retried install" a 0 "installed $(git -C "$CSS_DIR/a" rev-parse --short HEAD)"
  _css_expect_installs "retried install" 3
  _check_session_start_hook "$CSS_DIR/home-a" check-sync.sh "recovered settings sync" ""
  _css_expect "up to date after the retry" a 0 "up to date"
  _css_expect_installs "up to date after the retry" 3
}

# A failed fetch must not block the retry of an install the checkout already holds.
_css_check_offline_install() {
  _css_remote_commit four
  : >"$CSS_DIR/home-a/install-fail"
  _css_expect "failing install before going offline" a 1 "error: install.sh failed*"
  rm -f "$CSS_DIR/home-a/install-fail"
  git -C "$CSS_DIR/a" remote set-url origin "$CSS_DIR/no-remote.git"
  _css_expect "offline" a 1 "error: git fetch failed*"
  _css_expect_installs "offline install retry" 5
  git -C "$CSS_DIR/a" remote set-url origin "$CSS_DIR/remote.git"
  _css_expect "back online" a 0 "up to date"
  _css_expect_installs "back online" 5
}

_css_expect_config_current() {
  if [ "$(git -C "$CSS_CONFIG_DIR" rev-parse HEAD)" != \
    "$(git --git-dir="$CSS_DIR/config.git" rev-parse HEAD)" ]; then
    echo "sync-settings.sh test failed ($1): the config checkout was not fast-forwarded" >&2
    cat "$CSS_DIR/sync.log" >&2
    exit 1
  fi
}

# The config checkout follows its origin and never triggers an install.
_css_check_config() {
  _check_bare_repo "$CSS_DIR/config.git"
  git clone --quiet "$CSS_DIR/config.git" "$CSS_CONFIG_DIR"
  _check_bare_commit "$CSS_DIR/config.git" config "plans-remote one"
  _css_expect "config behind" a 0 "up to date"
  _css_expect_config_current "config behind"
  _css_expect_installs "config behind" 5
}

# Neither checkout's state keeps the other from syncing.
_css_check_config_independent() {
  printf 'dirty\n' >"$CSS_CONFIG_DIR/local"
  _css_remote_commit five
  _css_expect "dirty config" a 0 "pulled *, installed"
  if ! grep -q 'sync-config: note: skipped config checkout (uncommitted changes)' "$CSS_DIR/sync.log"; then
    echo "sync-settings.sh test failed: a dirty config checkout was not reported:" >&2
    cat "$CSS_DIR/sync.log" >&2
    exit 1
  fi
  rm -f "$CSS_CONFIG_DIR/local"

  git -C "$CSS_DIR/a" checkout --quiet -b aside
  _check_bare_commit "$CSS_DIR/config.git" config "plans-remote two"
  _css_expect "settings on a branch" a 0 "note: skipped (on aside, not main)"
  _css_expect_config_current "settings on a branch"
  git -C "$CSS_DIR/a" checkout --quiet main
}

# Args: $1=case, $2=glob of the logged cause. The settings checkout still pulls and installs,
# and the run ends in an error.
_css_expect_config_failure() {
  _css_remote_commit "$(printf '%s' "$1" | tr ' ' '-')"
  _css_expect "$1" a 1 "pulled *, installed"
  if ! grep -q "sync-config: error: $2" "$CSS_DIR/sync.log"; then
    echo "sync-settings.sh test failed ($1): wanted the cause:" >&2
    cat "$CSS_DIR/sync.log" >&2
    exit 1
  fi
}

_css_check_config_failures() {
  git -C "$CSS_CONFIG_DIR" commit --quiet --allow-empty -m local
  _css_expect_config_failure "config ahead" ".* is ahead of or has diverged"
  _check_bare_commit "$CSS_DIR/config.git" config "plans-remote three"
  _css_expect_config_failure "config diverged" ".* is ahead of or has diverged"
  git -C "$CSS_CONFIG_DIR" reset --quiet --hard origin/main

  git -C "$CSS_CONFIG_DIR" checkout --quiet -b topic
  _css_expect_config_failure "config on a branch" "config checkout .* is on topic, not main"
  git -C "$CSS_CONFIG_DIR" checkout --quiet --detach
  _css_expect_config_failure "config detached" "config checkout .* is on a detached HEAD, not main"
  git -C "$CSS_CONFIG_DIR" checkout --quiet main

  git -C "$CSS_CONFIG_DIR" remote remove origin
  _css_expect_config_failure "config without origin" "git fetch failed"
  git -C "$CSS_CONFIG_DIR" remote add origin "$CSS_DIR/no-remote.git"
  _css_expect_config_failure "config offline" "git fetch failed"

  git -C "$CSS_CONFIG_DIR" remote set-url origin "$CSS_DIR/config.git"
  _css_expect "config recovered" a 0 "up to date"
  _css_expect_config_current "config recovered"
}

# Args: $1=case, $2=the syncs check-sync.sh warns about, of "config" and "settings".
_css_expect_warnings() {
  _cssw_out=$(HOME="$CSS_DIR/home-a" "$CSS_DIR/home-a/.claude/hooks/check-sync.sh")
  _cssw_have=""
  for _cssw_sync in config settings; do
    case "$_cssw_out" in
      *"$_cssw_sync sync failed: "*) _cssw_have="$_cssw_have${_cssw_have:+ }$_cssw_sync" ;;
    esac
  done
  if [ "$_cssw_have" != "$2" ]; then
    echo "check-sync.sh test failed ($1): wanted warnings '$2', got: $_cssw_out" >&2
    exit 1
  fi
}

# A config outcome never changes what check-sync.sh reports about the settings checkout, and
# the reverse.
_css_check_config_warnings() {
  _css_remote_commit six
  : >"$CSS_DIR/home-a/install-fail"
  _css_expect "failing install, good config" a 1 "error: install.sh failed*"
  _css_expect_warnings "settings failed" "settings"
  git -C "$CSS_DIR/a" checkout --quiet -b held
  _css_expect "config synced, settings skipped" a 0 "note: skipped (on held, not main)"
  _css_expect_warnings "config success after a settings error" "settings"
  git -C "$CSS_CONFIG_DIR" remote set-url origin "$CSS_DIR/no-remote.git"
  _css_expect "config offline, settings skipped" a 1 "note: skipped (on held, not main)"
  _css_expect_warnings "config error after a settings error" "config settings"
  git -C "$CSS_DIR/a" checkout --quiet main
  rm -f "$CSS_DIR/home-a/install-fail"
  _css_expect "settings recovered, config offline" a 1 "installed *"
  _css_expect_warnings "settings success after a config error" "config"
  printf 'dirty\n' >"$CSS_CONFIG_DIR/local"
  _css_expect "config skipped" a 0 "up to date"
  _css_expect_warnings "a skip is not an outcome" "config"
  rm -f "$CSS_CONFIG_DIR/local"
  git -C "$CSS_CONFIG_DIR" remote set-url origin "$CSS_DIR/config.git"
  _css_expect "config back" a 0 "up to date"
  _css_expect_warnings "config recovered" ""
}

# An unborn main fails a step that reports nothing itself. Removing the checkout then clears
# the error.
_css_check_config_unreported() {
  mv "$CSS_CONFIG_DIR" "$CSS_DIR/config-aside"
  git init --quiet -b main "$CSS_CONFIG_DIR"
  git -C "$CSS_CONFIG_DIR" remote add origin "$CSS_DIR/config.git"
  _css_expect "unreported config failure" a 1 "up to date"
  _css_expect_warnings "unreported config failure" "config"
  rm -rf "$CSS_CONFIG_DIR"
  _css_expect "no config checkout" a 0 "up to date"
  _css_expect_warnings "config checkout removed" ""
}

_check_sync_settings() (
  readonly CSS_DIR="$1"
  readonly CSS_CONFIG_DIR="$CSS_DIR/home-a/.config/agent-settings"
  _check_git_identity "$CSS_DIR"
  _css_setup
  _css_check_pull
  _css_check_skips
  _css_check_lock
  _css_check_diverged
  _css_check_install_failure
  _css_check_warning
  _css_check_offline_install
  _css_check_config
  _css_check_config_independent
  _css_check_config_failures
  _css_check_config_warnings
  _css_check_config_unreported
)

# Claude Code memory sync between two machines, a and b, whose homes differ.
_csm_machine() {
  mkdir -p "$CSM_DIR/$1/.claude"
  git clone --quiet "$CSM_DIR/remote.git" "$CSM_DIR/$1/.claude/plans"
}

# Prints the memory directory of project $2 (default src-proj) on machine $1.
_csm_mem() {
  printf '%s/.claude/projects/%s-%s/memory' "$CSM_DIR/$1" \
    "$(printf '%s' "$CSM_DIR/$1" | tr -c 'A-Za-z0-9' '-')" "${2:-src-proj}"
}

# Args: $1=machine, $2=file, $3...=lines.
_csm_write() {
  _csmw_dir=$(_csm_mem "$1")
  _csmw_file="$_csmw_dir/$2"
  shift 2
  mkdir -p "$_csmw_dir"
  printf '%s\n' "$@" >"$_csmw_file"
}

_csm_sync() {
  if ! HOME="$CSM_DIR/$1" AGENT_PLANS_DIR="$CSM_DIR/$1/.claude/plans" \
    "$REPO_DIR/dot-claude/hooks/sync-plans.sh" >"$CSM_DIR/sync.out" 2>"$CSM_DIR/sync.err"; then
    echo "memory sync test failed: sync on $1 exited non-zero:" >&2
    cat "$CSM_DIR/sync.out" "$CSM_DIR/sync.err" >&2
    exit 1
  fi
}

# Args: $1=case, $2=machine, $3=file, $4...=expected lines in any order, none if absent.
_csm_expect() {
  _csme_case="$1"
  _csme_file="$(_csm_mem "$2")/$3"
  shift 3
  _csme_want=""
  [ "$#" -eq 0 ] || _csme_want=$(printf '%s\n' "$@" | sort)
  _csme_got=""
  [ ! -e "$_csme_file" ] || _csme_got=$(sort "$_csme_file")
  if [ "$_csme_got" != "$_csme_want" ]; then
    echo "memory sync test failed ($_csme_case): $_csme_file holds '$_csme_got', want '$_csme_want'" >&2
    cat "$CSM_DIR/sync.out" "$CSM_DIR/sync.err" >&2
    exit 1
  fi
}

_csm_expect_log() {
  if ! grep -q "$2" "$CSM_DIR/sync.out" "$CSM_DIR/sync.err"; then
    echo "memory sync test failed ($1): no '$2' in the log:" >&2
    cat "$CSM_DIR/sync.out" "$CSM_DIR/sync.err" >&2
    exit 1
  fi
}

_csm_check_first_sync() {
  _csm_write a MEMORY.md from-a
  _csm_write a a.md alpha
  _csm_write a .DS_Store junk
  _csm_write b MEMORY.md from-b
  mkdir -p "$CSM_DIR/a/.claude/projects/-elsewhere-proj/memory"
  printf 'outside\n' >"$CSM_DIR/a/.claude/projects/-elsewhere-proj/memory/MEMORY.md"
  _csm_sync a
  _csm_expect_log "first sync" "sync-plans: synced memory, pushed"
  _cmcf_files=$(git --git-dir="$CSM_DIR/remote.git" ls-tree -r --name-only HEAD memory | tr '\n' ' ')
  if [ "$_cmcf_files" != "memory/.gitattributes memory/src-proj/MEMORY.md memory/src-proj/a.md " ]; then
    echo "memory sync test failed (first sync): the remote holds '$_cmcf_files'" >&2
    exit 1
  fi
  _csm_sync b
  _csm_expect "existing index on b" b MEMORY.md from-a from-b
  _csm_expect "received file" b a.md alpha
  _csm_sync a
  _csm_expect "returned index" a MEMORY.md from-a from-b
  _csm_sync a
  _csm_expect_log "idle sync" "sync-plans: no changes$"
}

_csm_check_index_union() {
  printf 'added-on-a\n' >>"$(_csm_mem a)/MEMORY.md"
  printf 'added-on-b\n' >>"$(_csm_mem b)/MEMORY.md"
  _csm_sync a
  _csm_sync b
  _csm_sync a
  _csm_expect "union on a" a MEMORY.md from-a from-b added-on-a added-on-b
  _csm_expect "union on b" b MEMORY.md from-a from-b added-on-a added-on-b
}

_csm_check_delete() {
  rm "$(_csm_mem a)/a.md"
  _csm_sync a
  _csm_sync b
  _csm_expect "delete reaches b" b a.md
  _csm_sync a
  _csm_expect "delete stays on a" a a.md
}

_csm_check_conflict() {
  _csm_write a t.md base
  _csm_sync a
  _csm_sync b
  _csm_write a t.md edit-a
  _csm_write b t.md edit-b
  _csm_sync a
  _csm_sync b
  _csm_expect_log "conflict" "note: memory changed here and elsewhere"
  _csm_expect "later sync wins" b t.md edit-b
  _csm_sync a
  _csm_expect "later sync reaches a" a t.md edit-b
}

# A file edited on one side and deleted on the other survives, whichever syncs first.
_csm_check_modify_delete() {
  rm "$(_csm_mem a)/t.md"
  _csm_write b t.md kept-b
  _csm_sync a
  _csm_sync b
  _csm_expect "edit after delete" b t.md kept-b
  _csm_sync a
  _csm_expect "edit restored on a" a t.md kept-b
  _csm_write a t.md kept-a
  rm "$(_csm_mem b)/t.md"
  _csm_sync a
  _csm_sync b
  _csm_expect "delete after edit" b t.md kept-a
}

_csm_check_missing_dir() {
  rm -rf "$(_csm_mem b)"
  _csm_sync b
  _csm_expect "recreated dir" b MEMORY.md from-a from-b added-on-a added-on-b
  _csm_sync a
  _csm_expect "not a deletion" a t.md kept-a
}

_csm_check_write_during_sync() {
  _csm_write a late.md from-a
  _csm_sync a
  _cmcw_hook="$CSM_DIR/b/.claude/plans/.git/hooks/post-commit"
  printf '#!/bin/sh\necho written-late >"%s/during.md"\n' "$(_csm_mem b)" >"$_cmcw_hook"
  chmod +x "$_cmcw_hook"
  _csm_write b own.md own
  _csm_sync b
  rm "$_cmcw_hook"
  _csm_expect "late write kept" b during.md written-late
  _csm_expect "restore deferred" b late.md
  _csm_sync b
  _csm_expect "restore on the next run" b late.md from-a
  _csm_sync a
  _csm_expect "late write synced" a during.md written-late
  _csm_expect "own write synced" a own.md own
}

_csm_check_emptied_dir() {
  rm "$(_csm_mem a)"/*.md
  _csm_sync a
  _csm_sync b
  _csm_expect "last index removed" b MEMORY.md
  _csm_expect "last file removed" b own.md
}

# A rejected push leaves local memory alone, and the next run merges again.
_csm_check_rejected_push() {
  _csm_write a race.md base
  _csm_sync a
  _csm_sync b
  _csm_write a race.md race-a
  _csm_write b race.md race-b
  _cmcp_hook="$CSM_DIR/b/.claude/plans/.git/hooks/pre-push"
  cat >"$_cmcp_hook" <<HOOK
#!/bin/sh
rm "$_cmcp_hook"
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
HOME="$CSM_DIR/a" AGENT_PLANS_DIR="$CSM_DIR/a/.claude/plans" "$REPO_DIR/dot-claude/hooks/sync-plans.sh" >/dev/null 2>&1
HOOK
  chmod +x "$_cmcp_hook"
  if HOME="$CSM_DIR/b" AGENT_PLANS_DIR="$CSM_DIR/b/.claude/plans" \
    "$REPO_DIR/dot-claude/hooks/sync-plans.sh" >"$CSM_DIR/sync.out" 2>"$CSM_DIR/sync.err"; then
    echo "memory sync test failed (rejected push): the run succeeded" >&2
    exit 1
  fi
  _csm_expect_log "rejected push" "error: git push of memory failed"
  _csm_expect "local untouched" b race.md race-b
  _csm_sync b
  _csm_expect "retry after rejection" b race.md race-b
  _csm_sync a
  _csm_expect "retry reaches a" a race.md race-b
}

# A cherry-pick that fails with nothing unmerged, as when signing fails, must not drop the
# snapshot: the run fails and leaves no cherry-pick behind, and the next run pushes it.
_csm_check_failed_pick() {
  _cmcf_plans="$CSM_DIR/a/.claude/plans"
  _csm_write a sign.md base
  _csm_sync a
  _csm_write a sign.md base edited
  git -C "$_cmcf_plans" config commit.gpgsign true
  git -C "$_cmcf_plans" config gpg.program false
  _cmcf_rc=0
  HOME="$CSM_DIR/a" AGENT_PLANS_DIR="$_cmcf_plans" \
    "$REPO_DIR/dot-claude/hooks/sync-plans.sh" >"$CSM_DIR/sync.out" 2>"$CSM_DIR/sync.err" || _cmcf_rc=$?
  if [ "$_cmcf_rc" -ne 1 ] || ! grep -q ' sync-plans: error: ' "$CSM_DIR/sync.err"; then
    echo "memory sync test failed (failed pick): expected exit 1 and a logged error, got exit $_cmcf_rc:" >&2
    cat "$CSM_DIR/sync.out" "$CSM_DIR/sync.err" >&2
    exit 1
  fi
  _csm_expect "failed pick keeps local memory" a sign.md base edited
  if git -C "$_cmcf_plans" rev-parse --quiet --verify CHERRY_PICK_HEAD >/dev/null; then
    echo "memory sync test failed (failed pick): CHERRY_PICK_HEAD remains" >&2
    exit 1
  fi
  git -C "$_cmcf_plans" config --unset commit.gpgsign
  git -C "$_cmcf_plans" config --unset gpg.program
  _csm_sync a
  _csm_sync b
  _csm_expect "snapshot pushed once signing works" b sign.md base edited
}

_csm_check_ignored_file() {
  _csm_write a x.local.md ignored
  _csm_sync a
  printf '*.local.md\n' >"$CSM_DIR/ignore"
  git config --file "$GIT_CONFIG_GLOBAL" core.excludesFile "$CSM_DIR/ignore"
  _csm_sync a
  _csm_sync b
  git config --file "$GIT_CONFIG_GLOBAL" --unset core.excludesFile
  _csm_expect "ignored file kept" b x.local.md ignored
}

# A file removed from one project and a similar one added to another is not a rename.
_csm_check_no_renames() {
  _csm_write a same.md one two three four
  _csm_sync a
  _csm_sync b
  _cmcr_other=$(_csm_mem a other)
  mkdir -p "$_cmcr_other"
  mv "$(_csm_mem a)/same.md" "$_cmcr_other/same.md"
  _csm_write b same.md one two three four five
  _csm_sync a
  _csm_sync b
  _csm_expect "edit stays in its project" b same.md one two three four five
}

# A machine with no record of a sync keeps the shared version and saves its own.
_csm_check_unrecorded() {
  _csm_machine c
  _csm_write c race.md stale-c
  _csm_write c new.md new-c
  _csm_sync c
  _csm_expect_log "unrecorded conflict" "kept the shared version"
  _csm_expect "shared version wins" c race.md race-b
  _csm_expect "local-only file kept" c new.md new-c
  _cmcu_saved=$(git -C "$CSM_DIR/c/.claude/plans" show refs/memory/overridden:memory/src-proj/race.md)
  if [ "$_cmcu_saved" != stale-c ]; then
    echo "memory sync test failed (unrecorded conflict): refs/memory/overridden holds '$_cmcu_saved'" >&2
    exit 1
  fi
  git -C "$CSM_DIR/c/.claude/plans" update-ref -d refs/memory/synced
  _csm_sync c
  _csm_expect_log "identical memory without a record" "sync-plans: no changes$"
}

_check_sync_memory() (
  readonly CSM_DIR="$1"
  mkdir -p "$CSM_DIR"
  _check_git_identity "$CSM_DIR"
  _check_bare_repo "$CSM_DIR/remote.git"
  _csm_machine a
  _csm_machine b
  _csm_check_first_sync
  _csm_check_index_union
  _csm_check_delete
  _csm_check_conflict
  _csm_check_modify_delete
  _csm_check_missing_dir
  _csm_check_write_during_sync
  _csm_check_rejected_push
  _csm_check_failed_pick
  _csm_check_ignored_file
  _csm_check_no_renames
  _csm_check_unrecorded
  _csm_check_emptied_dir
)

_check_links_hook() {
  _clh_dir="$1"
  _run_install "$_clh_dir" "check-links.sh setup"

  _clh_out=$(HOME="$_clh_dir" "$_clh_dir/.claude/hooks/check-links.sh")
  if [ -n "$_clh_out" ]; then
    echo "check-links.sh hook test failed: healthy install emitted output: $_clh_out" >&2
    exit 1
  fi

  # Break one symlink and stale settings checksum simultaneously; both must surface in valid JSON.
  rm -f "$_clh_dir/.claude/commands"
  ln -s /nonexistent-agent-settings-target "$_clh_dir/.claude/commands"
  echo "0 0" >"$_clh_dir/.claude/.agent-settings-settings.cksum"
  _clh_out=$(HOME="$_clh_dir" "$_clh_dir/.claude/hooks/check-links.sh")
  printf '%s' "$_clh_out" | jq -e \
    '(.systemMessage | contains("symlinks are broken")) and (.systemMessage | contains("settings.json is out of date")) and .hookSpecificOutput.hookEventName == "SessionStart"' \
    >/dev/null || {
    echo "check-links.sh hook test failed: expected combined warnings in valid JSON, got: $_clh_out" >&2
    exit 1
  }

  _clh_repo="$_clh_dir/repo"
  mkdir -p "$_clh_repo/dot-claude/hooks" "$_clh_repo/bin/lib"
  cp "$REPO_DIR/dot-claude/hooks/check-links.sh" "$_clh_repo/dot-claude/hooks/"
  cp "$REPO_DIR/bin/lib/common.sh" "$_clh_repo/bin/lib/"
  cp "$REPO_DIR/harnesses" "$_clh_repo/harnesses"
  printf 'lonely\n' >"$_clh_repo/links"
  _clh_rc=0
  _clh_out=$(HOME="$_clh_dir" "$_clh_repo/dot-claude/hooks/check-links.sh" 2>/dev/null) || _clh_rc=$?
  if [ "$_clh_rc" -ne 0 ] ||
    ! printf '%s' "$_clh_out" | jq -e '.systemMessage | contains("links table has a row without a destination")' >/dev/null; then
    echo "check-links.sh hook test failed: a malformed links table gave exit $_clh_rc and: $_clh_out" >&2
    exit 1
  fi
}

# Runs check-plan.sh, writing stderr to $3; returns hook exit code.
# Args: $1=home, $2=payload, $3=stderr_file, $4=plans_dir, $5=check_exit, $6=hook_exit
_cph_run() {
  _cphr_home="$1"
  _cphr_payload="$2"
  _cphr_err="$3"
  _cphr_plans="${4:-}"
  _cphr_check_exit="${5:-}"
  _cphr_hook_exit="${6:-}"
  _cphr_rc=0
  printf '%s' "$_cphr_payload" |
    HOME="$_cphr_home" AGENT_PLANS_DIR="$_cphr_plans" \
    STUB_CHECK_EXIT="$_cphr_check_exit" STUB_HOOK_EXIT="$_cphr_hook_exit" \
    "$_cphr_home/.claude/hooks/check-plan.sh" >/dev/null 2>"$_cphr_err" || _cphr_rc=$?
  return "$_cphr_rc"
}

_cpe_expect() {
  _cpee_dir="$1"
  _cpee_case="$2"
  _cpee_want_rc="$3"
  _cpee_payload="$4"
  _cpee_want_sub="${5:-}"
  _cpee_err="$_cpee_dir/plan-evidence.err"
  _cpee_rc=0
  _cph_run "$_cpee_dir" "$_cpee_payload" "$_cpee_err" || _cpee_rc=$?
  if [ "$_cpee_rc" -ne "$_cpee_want_rc" ]; then
    echo "check-plan.sh evidence test failed ($_cpee_case): expected exit $_cpee_want_rc, got $_cpee_rc" >&2
    exit 1
  fi
  _cpee_stderr=$(cat "$_cpee_err")
  case "$_cpee_stderr" in
    *"$_cpee_want_sub"*) ;;
    *)
      echo "check-plan.sh evidence test failed ($_cpee_case): stderr lacks '$_cpee_want_sub'" >&2
      exit 1
      ;;
  esac
}

_check_plan_evidence() {
  _cpe_dir="$1"
  _cpe_plan="$_cpe_dir/.claude/plans/evidence-plan.md"

  printf '# T\n\n## Progress\n- [x] bare tick\n- [x] cited tick abc1234\n- [ ] open\n' >"$_cpe_plan"
  _cpe_payload=$(jq -n --arg p "$_cpe_plan" --arg c "## Progress
- [x] bare tick
- [x] cited tick abc1234" '{tool_input: {file_path: $p, content: $c}}')
  _cpe_expect "$_cpe_dir" "write flags bare tick" 2 "$_cpe_payload" \
    "evidence-plan: unevidenced-tick (cite a commit, #number, or command): - [x] bare tick"
  if grep -q "cited tick" "$_cpe_dir/plan-evidence.err"; then
    echo "check-plan.sh evidence test failed: cited tick was flagged" >&2
    exit 1
  fi

  _cpe_payload=$(jq -n --arg p "$_cpe_plan" '{tool_input: {file_path: $p, new_string: "- [ ] open"}}')
  _cpe_expect "$_cpe_dir" "edit of other text leaves old ticks alone" 0 "$_cpe_payload"

  _cpe_payload=$(jq -n --arg p "$_cpe_plan" '{tool_input: {file_path: $p, new_string: "- [x] bare tick"}}')
  _cpe_expect "$_cpe_dir" "edit that ticks a bare line flags it" 2 "$_cpe_payload" "bare tick"

  _cpe_payload=$(jq -n --arg p "$_cpe_plan" '{tool_input: {file_path: $p, old_string: "[ ] bare", new_string: "[x] bare"}}')
  _cpe_expect "$_cpe_dir" "partial-line tick edit flags bare line" 2 "$_cpe_payload" "bare tick"

  printf '# T\n\n- [x] bare tick outside any Progress section\n' >"$_cpe_plan"
  _cpe_payload=$(jq -n --arg p "$_cpe_plan" '{tool_input: {file_path: $p, content: "- [x] bare tick outside any Progress section"}}')
  _cpe_expect "$_cpe_dir" "plan without Progress is untouched" 0 "$_cpe_payload"

  printf '# T\n\n## Progress\n- [x] done abc1234\n\n## Notes\n- [x] bare tick in notes\n' >"$_cpe_plan"
  _cpe_payload=$(jq -n --arg p "$_cpe_plan" '{tool_input: {file_path: $p, content: "- [x] bare tick in notes"}}')
  _cpe_expect "$_cpe_dir" "tick outside the Progress section is ignored" 0 "$_cpe_payload"
  rm -f "$_cpe_plan"
}

readonly PLAN_HOOK_CHILD="child-plan"
readonly PLAN_HOOK_PARENT="parent-plan"

_cph_setup() {
  _cphs_dir="$1"
  _run_install "$_cphs_dir" "check-plan.sh setup"
  mkdir -p "$_cphs_dir/.claude/plans" "$_cphs_dir/.local/bin"
  : >"$_cphs_dir/.claude/plans/$PLAN_HOOK_CHILD.md"
  : >"$_cphs_dir/.claude/plans/$PLAN_HOOK_PARENT.md"

  cat >"$_cphs_dir/.local/bin/pentimento" <<STUB
#!/bin/sh
set -eu
case "\$1" in
  hook)
    cat >/dev/null
    [ -z "\${STUB_HOOK_EXIT:-}" ] || exit "\$STUB_HOOK_EXIT"
    ;;
  list)
    printf 'id\ttitle\tstatus\tpinned\tintent\ttags\tparent\tproject\n'
    printf '$PLAN_HOOK_CHILD\tChild\tpartial\t\tunset\t\t$PLAN_HOOK_PARENT\tp\n'
    printf '$PLAN_HOOK_PARENT\tParent\tpartial\t\tunset\t\t\tp\n'
    ;;
  check)
    [ -z "\${STUB_CHECK_EXIT:-}" ] || exit "\$STUB_CHECK_EXIT"
    printf 'code\tid\tmessage\n'
    printf 'bad-vocab\t$PLAN_HOOK_CHILD\tchild has a bad vocabulary word\n'
    printf 'underived-project\t$PLAN_HOOK_CHILD\tchild project missing\n'
    printf 'pin-diverged\t$PLAN_HOOK_CHILD\tchild pin diverged\n'
    printf 'status-behind-progress\t$PLAN_HOOK_CHILD\tchild status behind progress\n'
    printf 'bad-lineage\t$PLAN_HOOK_PARENT\tparent has bad lineage\n'
    printf 'bad-space\tspaced plan\tspaced plan finding\n'
    exit 1
    ;;
esac
STUB
  chmod +x "$_cphs_dir/.local/bin/pentimento"
}

_cph_child_payload() {
  jq -n --arg p "$1/.claude/plans/$PLAN_HOOK_CHILD.md" '{tool_input: {file_path: $p}}'
}

_cph_findings() {
  _cphf_dir="$1"
  _cphf_err="$_cphf_dir/plan.err"
  _cphf_payload=$(_cph_child_payload "$_cphf_dir")
  _cphf_rc=0
  _cph_run "$_cphf_dir" "$_cphf_payload" "$_cphf_err" || _cphf_rc=$?
  _cphf_stderr=$(cat "$_cphf_err")
  if [ "$_cphf_rc" -ne 2 ]; then
    echo "check-plan.sh hook test failed: expected exit 2, got $_cphf_rc" >&2
    exit 1
  fi
  case "$_cphf_stderr" in
    *"$PLAN_HOOK_CHILD: bad-vocab: child has a bad vocabulary word"*) ;;
    *)
      echo "check-plan.sh hook test failed: missing id- and code-prefixed child finding" >&2
      exit 1
      ;;
  esac
  case "$_cphf_stderr" in
    *"$PLAN_HOOK_PARENT: bad-lineage: parent has bad lineage"*) ;;
    *)
      echo "check-plan.sh hook test failed: missing id- and code-prefixed parent finding" >&2
      exit 1
      ;;
  esac
  case "$_cphf_stderr" in
    *"child project missing"* | *"child pin diverged"* | *"child status behind progress"*)
      echo "check-plan.sh hook test failed: filtered code leaked into output" >&2
      exit 1
      ;;
  esac
}

_cph_ignored_payloads() {
  _cphi_dir="$1"
  _cphi_err="$_cphi_dir/plan.err"
  _cphi_rc=0
  _cph_run "$_cphi_dir" '{"tool_input": {"file_path": "/elsewhere/notes.md"}}' "$_cphi_err" || _cphi_rc=$?
  if [ "$_cphi_rc" -ne 0 ]; then
    echo "check-plan.sh hook test failed: non-plan path expected exit 0, got $_cphi_rc" >&2
    exit 1
  fi

  _cphi_rc=0
  _cph_run "$_cphi_dir" '{"tool_input": null}' "$_cphi_err" || _cphi_rc=$?
  if [ "$_cphi_rc" -ne 0 ]; then
    echo "check-plan.sh hook test failed: null tool_input expected exit 0, got $_cphi_rc" >&2
    exit 1
  fi
}

_cph_spaced_path() {
  _cphx_dir="$1"
  _cphx_err="$_cphx_dir/plan.err"
  mkdir -p "$_cphx_dir/plans dir"
  _cphx_spaced=$(jq -n --arg p "$_cphx_dir/plans dir/spaced plan.md" '{tool_input: {file_path: $p}}')
  _cphx_rc=0
  # Trailing slash on AGENT_PLANS_DIR must still match.
  _cph_run "$_cphx_dir" "$_cphx_spaced" "$_cphx_err" "$_cphx_dir/plans dir/" || _cphx_rc=$?
  _cphx_stderr=$(cat "$_cphx_err")
  if [ "$_cphx_rc" -ne 2 ]; then
    echo "check-plan.sh hook test failed: spaced path with trailing slash expected exit 2, got $_cphx_rc" >&2
    exit 1
  fi
  case "$_cphx_stderr" in
    *"bad-space: spaced plan finding"*) ;;
    *)
      echo "check-plan.sh hook test failed: missing finding for plan path with a space" >&2
      exit 1
      ;;
  esac
}

_cph_pentimento_failures() {
  _cphe_dir="$1"
  _cphe_err="$_cphe_dir/plan.err"
  _cphe_payload=$(_cph_child_payload "$_cphe_dir")
  _cphe_rc=0
  _cph_run "$_cphe_dir" "$_cphe_payload" "$_cphe_err" "" "3" || _cphe_rc=$?
  if [ "$_cphe_rc" -eq 0 ] || [ "$_cphe_rc" -eq 2 ]; then
    echo "check-plan.sh hook test failed: pentimento check exit 3 expected failure, got $_cphe_rc" >&2
    exit 1
  fi

  _cphe_rc=0
  _cph_run "$_cphe_dir" "$_cphe_payload" "$_cphe_err" "" "" "2" || _cphe_rc=$?
  if [ "$_cphe_rc" -ne 1 ]; then
    echo "check-plan.sh hook test failed: pentimento hook exit 2 must map to exit 1, got $_cphe_rc" >&2
    exit 1
  fi
}

_cph_no_binary() {
  _cphb_dir="$1"
  _cphb_payload=$(_cph_child_payload "$_cphb_dir")
  mv "$_cphb_dir/.local/bin/pentimento" "$_cphb_dir/.local/bin/pentimento.off"
  _cphb_rc=0
  _cph_run "$_cphb_dir" "$_cphb_payload" "$_cphb_dir/plan.err" || _cphb_rc=$?
  if [ "$_cphb_rc" -ne 0 ]; then
    echo "check-plan.sh hook test failed: missing pentimento expected exit 0, got $_cphb_rc" >&2
    exit 1
  fi
}

_check_plan_hook() {
  _cph_setup "$1"
  _cph_findings "$1"
  _cph_ignored_payloads "$1"
  _cph_spaced_path "$1"
  _cph_pentimento_failures "$1"
  _check_plan_evidence "$1"
  _cph_no_binary "$1"
}

# Runs SessionStart hook $2 installed in HOME $1 and asserts it exits 0, silent when
# $4 is empty, else warning with JSON containing $4. $3=case name.
_check_session_start_hook() {
  _cssh_home="$1"
  _cssh_hook="$2"
  _cssh_case="$3"
  _cssh_want="$4"
  _cssh_out=$(HOME="$_cssh_home" "$_cssh_home/.claude/hooks/$_cssh_hook") || {
    echo "$_cssh_hook hook test failed ($_cssh_case): non-zero exit" >&2
    exit 1
  }
  if [ -z "$_cssh_want" ] && [ -n "$_cssh_out" ]; then
    echo "$_cssh_hook hook test failed ($_cssh_case): expected no output, got: $_cssh_out" >&2
    exit 1
  fi
  if [ -n "$_cssh_want" ]; then
    printf '%s' "$_cssh_out" | jq -e --arg want "$_cssh_want" \
      '(.systemMessage | contains($want)) and (.hookSpecificOutput.additionalContext | contains($want)) and .hookSpecificOutput.hookEventName == "SessionStart"' >/dev/null || {
      echo "$_cssh_hook hook test failed ($_cssh_case): expected JSON containing '$_cssh_want', got: $_cssh_out" >&2
      exit 1
    }
  fi
}

# Every hook run starts a background refresh of ~/.claude/funes-status.txt in HOME $1; wait
# until the last one has replaced it.
_cfh_await_idle() {
  _cfi_tries=0
  until [ -f "$1/funes.started" ] && [ -z "$(find "$1/.claude" -name 'funes-status.txt.*')" ]; do
    _cfi_tries=$((_cfi_tries + 1))
    if [ "$_cfi_tries" -gt 100 ]; then
      echo "check-funes.sh hook test failed: refresh did not finish in $1" >&2
      exit 1
    fi
    sleep 0.1
  done
}

_cfh_run() {
  # $1=home, $2=case name, $3=stderr of stub, $4=stdout of stub, $5=expected substring or ""
  printf '%s' "$3" >"$1/funes.err"
  printf '%s' "$4" >"$1/funes.out"
  rm -f "$1/.claude/funes-status.txt" "$1/funes.started"
  _check_session_start_hook "$1" check-funes.sh "$2, first run" ""
  _cfh_await_idle "$1"
  rm -f "$1/funes.started"
  _check_session_start_hook "$1" check-funes.sh "$2" "$5"
  _cfh_await_idle "$1"
}

_cfh_check_async() {
  _cfa_home="$1"
  cat >"$_cfa_home/.local/bin/funes" <<STUB
#!/bin/sh
: >"$_cfa_home/funes.started"
sleep 2
echo "update available: funes 9.9.9 (you have 1.0.0)"
STUB
  rm -f "$_cfa_home/.claude/funes-status.txt" "$_cfa_home/funes.started"
  _check_session_start_hook "$_cfa_home" check-funes.sh "slow status, first run" ""
  if [ -f "$_cfa_home/.claude/funes-status.txt" ]; then
    echo "check-funes.sh hook test failed: the first run waited for funes status" >&2
    exit 1
  fi
  _cfh_await_idle "$_cfa_home"
  rm -f "$_cfa_home/funes.started"
  _check_session_start_hook "$_cfa_home" check-funes.sh "slow status, cached" "update available: funes 9.9.9"
  _cfh_await_idle "$_cfa_home"

  # A refresh in flight, as when funes hangs, must not gain a second process.
  rm -f "$_cfa_home/funes.started"
  printf '%s\n' "$$" >"$_cfa_home/.claude/funes-status.lock"
  HOME="$_cfa_home" "$_cfa_home/.claude/hooks/check-funes.sh" --refresh
  rm -f "$_cfa_home/.claude/funes-status.lock"
  if [ -f "$_cfa_home/funes.started" ]; then
    echo "check-funes.sh hook test failed: a second refresh ran while one held the lock" >&2
    exit 1
  fi
}

_check_funes_hook() {
  _cfh_dir="$1"
  _run_install "$_cfh_dir" "check-funes.sh setup"
  mkdir -p "$_cfh_dir/.local/bin"
  cat >"$_cfh_dir/.local/bin/funes" <<STUB
#!/bin/sh
: >"$_cfh_dir/funes.started"
cat "$_cfh_dir/funes.out"
cat "$_cfh_dir/funes.err" >&2
STUB
  chmod +x "$_cfh_dir/.local/bin/funes"

  _cfh_run "$_cfh_dir" "healthy" "" "memory: local
chunks: 1
" ""
  _cfh_run "$_cfh_dir" "stale integration" "note: the claude integration does not match this version of funes.
" "memory: local
" "does not match this version"
  _cfh_run "$_cfh_dir" "newer release" "" "memory: local
update available: funes 9.9.9 (you have 1.0.0)
" "update available: funes 9.9.9"
  _cfh_run "$_cfh_dir" "unreachable remote" "" "memory: hf://x (bound)
unreachable
" "remote memory unreachable"
  _cfh_run "$_cfh_dir" "unauthorized remote" "" "memory: hf://x (bound)
not authorized to read hf://x — set a Hugging Face token with read access to this dataset
" "not authorized to read hf://x"
  _cfh_run "$_cfh_dir" "secrets pending" "" "memory: hf://x (bound)
  24 pending row(s) hold secrets (Github×2) — run \`funes scrub\` first
" "run \`funes scrub\` first"

  _cfh_check_async "$_cfh_dir"

  rm -f "$_cfh_dir/.local/bin/funes"
  _check_session_start_hook "$_cfh_dir" check-funes.sh "no funes" ""
}

# Writes a transcript at HOME $1, path $2 under .claude/projects, with one reply from model $3
# sent now, or at timestamp $4.
_cah_transcript() {
  _caht_file="$1/.claude/projects/$2"
  _caht_stamp=${4:-$(jq -nr 'now | todate')}
  mkdir -p "$(dirname "$_caht_file")"
  printf '{"type":"assistant","message":{"model":"%s","id":"msg_1"},"timestamp":"%s"}\n' \
    "$3" "$_caht_stamp" >"$_caht_file"
}

# A copy of the hook in its own repository, so a case controls audited-models.
_cah_setup() {
  _cahs_repo="$1/repo"
  mkdir -p "$_cahs_repo/dot-claude/hooks" "$_cahs_repo/bin/lib" "$1/.claude"
  cp "$REPO_DIR/dot-claude/hooks/check-audit.sh" "$REPO_DIR/dot-claude/hooks/recent-models.awk" \
    "$_cahs_repo/dot-claude/hooks/"
  cp "$REPO_DIR/bin/lib/common.sh" "$_cahs_repo/bin/lib/"
  printf 'claude-opus-5-5\nclaude-sonnet-5-5\n' >"$_cahs_repo/audited-models"
  ln -s "$_cahs_repo/dot-claude/hooks" "$1/.claude/hooks"
}

_cah_check_silent() {
  _check_session_start_hook "$1" check-audit.sh "no projects directory" ""
  mkdir -p "$1/.claude/projects"
  _check_session_start_hook "$1" check-audit.sh "no transcripts" ""
  _cah_transcript "$1" "a/one.jsonl" claude-opus-5-5
  _cah_transcript "$1" "b/two.jsonl" claude-sonnet-5-5
  _cah_transcript "$1" "b/synthetic.jsonl" "<synthetic>"
  _check_session_start_hook "$1" check-audit.sh "all models listed" ""
  printf '{"message":{"model":"claude-opus-5-5","content":"\\"message\\":{\\"model\\":\\"claude-quoted-1\\""},"timestamp":"%s"}\n' \
    "$(jq -nr 'now | todate')" >"$1/.claude/projects/a/quoted.jsonl"
  _check_session_start_hook "$1" check-audit.sh "model quoted in message text" ""
  _cah_transcript "$1" "a/old.jsonl" claude-old-1
  touch -t 202001010000 "$1/.claude/projects/a/old.jsonl"
  _cah_transcript "$1" "a/session/nested.jsonl" claude-nested-1
  _check_session_start_hook "$1" check-audit.sh "old and nested transcripts" ""
  _cah_transcript "$1" "a/resumed.jsonl" claude-retired-1 2020-01-01T00:00:00.000Z
  _check_session_start_hook "$1" check-audit.sh "old reply in a resumed transcript" ""
  _cah_transcript "$1" "a/nul.jsonl" claude-opus-5-5
  printf '\000\n' >>"$1/.claude/projects/a/nul.jsonl"
  _check_session_start_hook "$1" check-audit.sh "NUL byte in a transcript" ""
}

_cah_check_unlisted() {
  _cah_transcript "$1" "a/zeta.jsonl" claude-zeta-9
  _cah_transcript "$1" "b/new.jsonl" claude-new-1
  _cah_transcript "$1" "b/again.jsonl" claude-new-1
  _check_session_start_hook "$1" check-audit.sh "unlisted models" ": claude-new-1 claude-zeta-9 --"
  _check_session_start_hook "$1" check-audit.sh "unlisted models, remedy" "/doctor prompt-audit"
  _check_session_start_hook "$1" check-audit.sh "unlisted models, list path" "/repo/audited-models"
  _check_session_start_hook "$1" check-audit.sh "unlisted models, publish" "commit and push"
}

# Root reads a mode-000 file, so the unreadable cases would not fail there.
_cah_check_unreadable() {
  [ "$(id -u)" -ne 0 ] || return 0
  chmod 000 "$1/.claude/projects/a/one.jsonl"
  _check_session_start_hook "$1" check-audit.sh "unreadable transcript" "could not scan"
  chmod 644 "$1/.claude/projects/a/one.jsonl"
  chmod 000 "$1/repo/audited-models"
  _check_session_start_hook "$1" check-audit.sh "unreadable list" "missing or unreadable"
  chmod 644 "$1/repo/audited-models"
}

_check_audit_hook() {
  _cah_setup "$1"
  _cah_check_silent "$1"
  _cah_check_unlisted "$1"
  _cah_check_unreadable "$1"
  rm -f "$1/repo/audited-models"
  _check_session_start_hook "$1" check-audit.sh "missing list" "missing or unreadable"
}

_check_plans_sync_hook() {
  _cpsh_dir="$1"
  _cpsh_log="$_cpsh_dir/.claude/plans-sync.log"
  _run_install "$_cpsh_dir" "check-sync.sh setup"
  _check_config_row "$_cpsh_dir" plans-remote "$_cpsh_dir/agent-plans.git"
  rm -f "$_cpsh_log"
  _check_session_start_hook "$_cpsh_dir" check-sync.sh "no log" ""

  printf '2026-01-01T00:00:00Z sync-plans: no changes\n' >"$_cpsh_log"
  _check_session_start_hook "$_cpsh_dir" check-sync.sh "successful sync" ""

  if HOME="$_cpsh_dir" AGENT_PLANS_DIR="$_cpsh_dir/not-a-repo" \
    "$_cpsh_dir/.claude/hooks/sync-plans.sh" >>"$_cpsh_log" 2>&1; then
    echo "check-sync.sh test setup failed: the sync did not fail" >&2
    exit 1
  fi
  printf 'fatal: trailing git output\n' >>"$_cpsh_log"
  printf '2026-01-02T00:00:00Z sync-plans: note: another sync is running; skipped\n' >>"$_cpsh_log"
  _check_session_start_hook "$_cpsh_dir" check-sync.sh "failed sync" \
    "sync-plans: error: $_cpsh_dir/not-a-repo is not a git repository"

  printf '2026-01-03T00:00:00Z sync-plans: committed abc1234, pushed\n' >>"$_cpsh_log"
  _check_session_start_hook "$_cpsh_dir" check-sync.sh "recovered sync" ""

  printf '2026-01-04T00:00:00Z sync-plans: error: git push failed\n' >>"$_cpsh_log"
  rm -f "$_cpsh_dir/.config/agent-settings/config"
  HOME="$_cpsh_dir" AGENT_PLANS_DIR="$_cpsh_dir/not-a-repo" \
    "$_cpsh_dir/.claude/hooks/sync-plans.sh" >>"$_cpsh_log" 2>&1
  _check_session_start_hook "$_cpsh_dir" check-sync.sh "plans repository no longer configured" ""
}

_cgg_run() {
  # $1=home, $2=project dir, $3=command; prints the hook's decision JSON, if any
  _cggr_payload=$(jq -n --arg cwd "$2" --arg cmd "$3" '{cwd: $cwd, tool_input: {command: $cmd}}')
  printf '%s' "$_cggr_payload" | HOME="$1" CLAUDE_PROJECT_DIR="$2" \
    "$1/.claude/hooks/guard-github.sh" 2>"$1/guard.err"
}

_cgg_expect() {
  # $1=home, $2=case name, $3=project dir, $4=command, $5=deny or allow, $6=text in the reason
  _cgge_rc=0
  _cgge_out=$(_cgg_run "$1" "$3" "$4") || _cgge_rc=$?
  case "$_cgge_rc:$_cgge_out" in
    0:*'"permissionDecision": "deny"'*"${6:-}"*) _cgge_got=deny ;;
    0:) _cgge_got=allow ;;
    *) _cgge_got="exit $_cgge_rc: $_cgge_out" ;;
  esac
  if [ "$_cgge_got" != "$5" ]; then
    echo "guard-github.sh test failed ($2): expected $5, got $_cgge_got" >&2
    cat "$1/guard.err" >&2
    exit 1
  fi
}

# A table that cannot be read must not let a guarded command through, in any project.
_cgg_expect_unreadable() {
  # $1=home, $2=case name
  _cggu_table="$1/.config/agent-settings/config"
  _cgg_expect "$1" "$2" /work/elsewhere 'gh repo delete example/a' deny "$_cggu_table"
  _cgg_expect "$1" "$2, settings project" /work/github-settings 'gh repo delete example/a' deny "$_cggu_table"
  _cgg_expect "$1" "$2, gh read" /work/elsewhere 'gh pr view 1' allow
  _cgg_expect "$1" "$2, gh only in the project path" /work/github 'ls -l' allow
}

_cgg_check_unreadable() {
  printf 'lonely\n' >>"$1/.config/agent-settings/config"
  _cgg_expect_unreadable "$1" "malformed row after the key"
  printf 'lonely\n' >"$1/.config/agent-settings/config"
  _cgg_expect_unreadable "$1" "malformed table"
  ln -sf "$1/missing" "$1/.config/agent-settings/config"
  _cgg_expect_unreadable "$1" "dangling table symlink"
}

_check_guard_github_hook() {
  _cgg_dir="$1"
  _run_install "$_cgg_dir" "guard-github.sh setup"
  _cgg_other="/work/elsewhere"

  _cgg_expect "$_cgg_dir" "no config" "$_cgg_other" 'gh repo edit example/a --description x' allow
  _check_config_row "$_cgg_dir" github-settings-repo example/github-settings

  _cgg_expect "$_cgg_dir" "repo edit" "$_cgg_other" 'gh repo edit example/a --description x' deny
  _cgg_expect "$_cgg_dir" "repo create" "$_cgg_other" 'gh repo create example/a --private' deny
  _cgg_expect "$_cgg_dir" "repo archive" "$_cgg_other" 'gh repo archive example/a --yes' deny
  _cgg_expect "$_cgg_dir" "deploy-key add" "$_cgg_other" 'gh repo deploy-key add key.pub -R example/a' deny
  _cgg_expect "$_cgg_dir" "api POST keys" "$_cgg_other" 'gh api -X POST repos/example/a/keys -f key=k' deny
  _cgg_expect "$_cgg_dir" "api implicit POST on repo" "$_cgg_other" 'gh api repos/example/a -f description=x' deny
  _cgg_expect "$_cgg_dir" "api DELETE keys id" "$_cgg_other" 'gh api --method DELETE repos/example/a/keys/1' deny
  _cgg_expect "$_cgg_dir" "api PUT protection" "$_cgg_other" 'gh api -X PUT repos/example/a/branches/main/protection' deny
  _cgg_expect "$_cgg_dir" "api PUT subscription" "$_cgg_other" 'gh api -X PUT repos/example/a/subscription -F subscribed=true' deny
  _cgg_expect "$_cgg_dir" "chained command" "$_cgg_other" 'cd a && gh repo edit example/a --visibility public' deny
  _cgg_expect "$_cgg_dir" "env prefix" "$_cgg_other" 'GH_HOST=github.com gh repo rename b -R example/a' deny
  _cgg_expect "$_cgg_dir" "env -i wrapper" "$_cgg_other" 'env -i GH_HOST=github.com gh repo edit example/a --description x' deny
  _cgg_expect "$_cgg_dir" "sudo -u wrapper" "$_cgg_other" 'sudo -u root gh repo edit example/a --description x' deny

  _cgg_expect "$_cgg_dir" "repo view" "$_cgg_other" 'gh repo view example/a' allow
  _cgg_expect "$_cgg_dir" "repo clone" "$_cgg_other" 'gh repo clone example/a' allow
  _cgg_expect "$_cgg_dir" "deploy-key list" "$_cgg_other" 'gh repo deploy-key list -R example/a' allow
  _cgg_expect "$_cgg_dir" "pr create" "$_cgg_other" 'gh pr create --title t' allow
  _cgg_expect "$_cgg_dir" "api GET keys" "$_cgg_other" 'gh api repos/example/a/keys' allow
  _cgg_expect "$_cgg_dir" "api POST comment" "$_cgg_other" 'gh api -X POST repos/example/a/issues/1/comments -f body=x' allow
  _cgg_expect "$_cgg_dir" "variable set" "$_cgg_other" 'gh variable set X --body y' allow
  _cgg_expect "$_cgg_dir" "non-gh command" "$_cgg_other" 'echo gh repo edit' allow
  _cgg_expect "$_cgg_dir" "line continuation" "$_cgg_other" 'gh repo \
  edit example/a --visibility public' deny
  _cgg_expect "$_cgg_dir" "attached short flags" "$_cgg_other" 'gh api -XPOST repos/example/a/keys -fkey=k' deny
  _cgg_expect "$_cgg_dir" "absolute gh path" "$_cgg_other" '/opt/homebrew/bin/gh repo edit example/a --description x' deny
  _cgg_expect "$_cgg_dir" "env wrapper" "$_cgg_other" 'env GH_HOST=github.com gh repo edit example/a --description x' deny
  _cgg_expect "$_cgg_dir" "subshell" "$_cgg_other" '(gh repo edit example/a --description x)' deny
  _cgg_expect "$_cgg_dir" "background separator" "$_cgg_other" 'sleep 1 & gh repo edit example/a --description x' deny
  _cgg_expect "$_cgg_dir" "global repo flag" "$_cgg_other" 'gh -R example/a repo edit --description x' deny
  _cgg_expect "$_cgg_dir" "quoted separator" "$_cgg_other" 'git commit -m "docs; gh repo edit x"' allow
  _cgg_expect "$_cgg_dir" "no gh in payload" "$_cgg_other" 'ls -l' allow
  _cgg_expect "$_cgg_dir" "settings repository project" "/work/github-settings" 'gh repo edit example/a --description x' allow
  _cgg_check_unreadable "$_cgg_dir"
}

_cqh_expect_lines() {
  if [ "$(wc -l <"$1" | tr -d ' ')" != "$2" ]; then
    echo "log-quota.sh hook test failed: $3" >&2
    exit 1
  fi
}

_check_quota_hook() {
  _cqh_dir="$1"
  _run_install "$_cqh_dir" "log-quota.sh setup"
  _cqh_log="$_cqh_dir/.claude/quota-log.jsonl"

  # Missing ~/.claude.json must exit 0 without error.
  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"

  printf '{"cachedUsageUtilization": {"fetchedAtMs": 1, "utilization": {"five_hour": {"utilization": 4, "resets_at": "a"}, "seven_day": {"utilization": 37, "resets_at": "b"}, "spend": {"enabled": true, "used": {"amount_minor": 1250, "currency": "USD", "exponent": 2}, "limit": {"amount_minor": 5000}, "cap": "c", "disabled_reason": "d"}, "extra_usage": {"is_enabled": true}}}}\n' \
    >"$_cqh_dir/.claude.json"

  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"
  if [ "$(jq -r '.seven_day.utilization' "$_cqh_log")" != 37 ]; then
    echo "log-quota.sh hook test failed: expected one line with seven_day.utilization 37" >&2
    exit 1
  fi
  if [ "$(jq -r '.spend.used.amount_minor' "$_cqh_log")" != 1250 ]; then
    echo "log-quota.sh hook test failed: expected spend.used.amount_minor 1250" >&2
    exit 1
  fi
  jq -e '.spend.limit == {amount_minor: 5000} and .spend.cap == "c" and .spend.disabled_reason == "d" and .extra_usage == {is_enabled: true}' \
    "$_cqh_log" >/dev/null || {
    echo "log-quota.sh hook test failed: expected spend limit, cap, disabled_reason and extra_usage" >&2
    exit 1
  }

  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"
  _cqh_expect_lines "$_cqh_log" 1 "an unchanged cache must append nothing"

  printf '{"cachedUsageUtilization": {"fetchedAtMs": 2, "utilization": {}}}\n' >"$_cqh_dir/.claude.json"
  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"
  _cqh_expect_lines "$_cqh_log" 2 "a refreshed cache must append one line"

  printf '{}\n' >"$_cqh_dir/.claude.json"
  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"
  _cqh_expect_lines "$_cqh_log" 2 "a missing cache must append nothing"

  printf '{"fetchedAtMs":3,"five_' >>"$_cqh_log"
  printf '{"cachedUsageUtilization": {"fetchedAtMs": 4, "utilization": {}}}\n' >"$_cqh_dir/.claude.json"
  HOME="$_cqh_dir" "$_cqh_dir/.claude/hooks/log-quota.sh"
  tail -n 1 "$_cqh_log" | jq -e '.fetchedAtMs == 4' >/dev/null || {
    echo "log-quota.sh hook test failed: a reading after a truncated line must get its own line" >&2
    exit 1
  }
}

_check_pin_model_hook() {
  _cpm_dir="$1"
  _run_install "$_cpm_dir" "Pin model hook setup"
  _cpm_file="$_cpm_dir/.claude/settings.json"
  _cpm_repo="$REPO_DIR/dot-claude/settings.json"
  _cpm_hook="$_cpm_dir/.claude/hooks/pin-model.sh"

  jq '.model = "fable" | .enabledPlugins = {"machine@local": true}' "$_cpm_file" >"$_cpm_file.tmp"
  mv "$_cpm_file.tmp" "$_cpm_file"
  chmod 600 "$_cpm_file"
  _cpm_status=0
  _cpm_out=$(HOME="$_cpm_dir" "$_cpm_hook" 2>"$_cpm_dir/stderr") || _cpm_status=$?
  if [ "$_cpm_status" -ne 0 ]; then
    echo "Pin model hook check failed: exit $_cpm_status on drift, expected 0" >&2
    cat "$_cpm_dir/stderr" >&2
    exit 1
  fi
  if [ -n "$_cpm_out" ]; then
    echo "Pin model hook check failed: the hook wrote to stdout" >&2
    exit 1
  fi
  if ! jq -e --slurpfile repo "$_cpm_repo" '.model == $repo[0].model' "$_cpm_file" >/dev/null; then
    echo "Pin model hook check failed: a drifted model was not restored" >&2
    exit 1
  fi
  if ! jq -e '.enabledPlugins["machine@local"] == true' "$_cpm_file" >/dev/null; then
    echo "Pin model hook check failed: a machine-only key was dropped" >&2
    exit 1
  fi
  if [ -z "$(find "$_cpm_file" -perm 600)" ]; then
    echo "Pin model hook check failed: a 0600 settings.json did not stay 0600" >&2
    exit 1
  fi

  _cpm_inode=$(ls -i "$_cpm_file")
  _cpm_status=0
  HOME="$_cpm_dir" "$_cpm_hook" >/dev/null 2>&1 || _cpm_status=$?
  if [ "$_cpm_status" -ne 0 ] || [ "$(ls -i "$_cpm_file")" != "$_cpm_inode" ]; then
    echo "Pin model hook check failed: a file with no drift was rewritten or the hook failed (exit $_cpm_status)" >&2
    exit 1
  fi

  cp "$_cpm_file" "$_cpm_dir/settings.good"
  printf 'not json {' >"$_cpm_file"
  _cpm_before=$(cksum <"$_cpm_file")
  _cpm_status=0
  HOME="$_cpm_dir" "$_cpm_hook" >/dev/null 2>"$_cpm_dir/stderr" || _cpm_status=$?
  if [ "$_cpm_status" -ne 1 ]; then
    echo "Pin model hook check failed: exit $_cpm_status on malformed JSON, expected 1" >&2
    exit 1
  fi
  if [ ! -s "$_cpm_dir/stderr" ]; then
    echo "Pin model hook check failed: no message on stderr for malformed JSON" >&2
    exit 1
  fi
  if [ "$(cksum <"$_cpm_file")" != "$_cpm_before" ]; then
    echo "Pin model hook check failed: malformed JSON was modified" >&2
    exit 1
  fi

  : >"$_cpm_file"
  _cpm_status=0
  HOME="$_cpm_dir" "$_cpm_hook" >/dev/null 2>&1 || _cpm_status=$?
  if [ "$_cpm_status" -ne 0 ] || [ -s "$_cpm_file" ]; then
    echo "Pin model hook check failed: an empty settings.json was not left alone (exit $_cpm_status)" >&2
    exit 1
  fi

  jq '.model = "fable"' "$_cpm_dir/settings.good" >"$_cpm_file"
  mkdir "$_cpm_dir/stub-bin"
  printf '#!/bin/sh\nexit 2\n' >"$_cpm_dir/stub-bin/jq"
  chmod +x "$_cpm_dir/stub-bin/jq"
  _cpm_status=0
  HOME="$_cpm_dir" PATH="$_cpm_dir/stub-bin:$PATH" "$_cpm_hook" >/dev/null 2>&1 || _cpm_status=$?
  if [ "$_cpm_status" -ne 1 ]; then
    echo "Pin model hook check failed: exit $_cpm_status when jq exits 2, expected 1" >&2
    exit 1
  fi

  # This shell is the live holder.
  printf '%s\n' "$$" >"$_cpm_dir/.claude/pin-model.lock"
  _cpm_status=0
  HOME="$_cpm_dir" "$_cpm_hook" >/dev/null 2>&1 || _cpm_status=$?
  if [ "$_cpm_status" -ne 0 ] || ! jq -e '.model == "fable"' "$_cpm_file" >/dev/null; then
    echo "Pin model hook check failed: the hook did not leave the file to the lock holder (exit $_cpm_status)" >&2
    exit 1
  fi
  if [ ! -e "$_cpm_dir/.claude/pin-model.lock" ]; then
    echo "Pin model hook check failed: the hook removed another run's lock" >&2
    exit 1
  fi
  rm -f "$_cpm_dir/.claude/pin-model.lock"
  cp "$_cpm_dir/settings.good" "$_cpm_file"
}

_check_install_hermetic() {
  _cih_root=$(_check_mktemp_dir "agent-settings-test")
  trap '_check_cleanup_dir "$_cih_root"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  # Every suite reads the config table under its own HOME, never the user's.
  unset XDG_CONFIG_HOME AGENT_PLANS_REMOTE AGENT_SETTINGS_CONFIG_REMOTE

  for _cih_suite in table-rows config-get basics prune settings preflight mcp funes-hint hooks antigravity-stop sync-plans sync-settings links plan quota pin-model funes plans-sync guard audit; do
    mkdir -p "$_cih_root/$_cih_suite"
  done

  _check_table_rows "$_cih_root/table-rows"
  _check_config_get "$_cih_root/config-get"
  _check_install_basics "$_cih_root/basics"
  _check_install_prune "$_cih_root/prune"
  _check_settings_merge "$_cih_root/settings"
  _check_settings_mode "$_cih_root/settings"
  _check_preflight "$_cih_root/preflight"
  _check_antigravity_mcp "$_cih_root/mcp"
  _check_funes_hint "$_cih_root/funes-hint"
  _check_antigravity_hooks "$_cih_root/hooks"
  _check_antigravity_stop_hook "$_cih_root/antigravity-stop"
  _check_sync_plans "$_cih_root/sync-plans"
  _check_sync_settings "$_cih_root/sync-settings"
  _check_sync_memory "$_cih_root/sync-memory"
  _check_links_hook "$_cih_root/links"
  _check_plan_hook "$_cih_root/plan"
  _check_quota_hook "$_cih_root/quota"
  _check_pin_model_hook "$_cih_root/pin-model"
  _check_funes_hook "$_cih_root/funes"
  _check_plans_sync_hook "$_cih_root/plans-sync"
  _check_guard_github_hook "$_cih_root/guard"
  _check_audit_hook "$_cih_root/audit"

  _check_cleanup_dir "$_cih_root"
  trap - EXIT INT TERM
}

_validate_shell_scripts() {
  if ! command -v shellcheck >/dev/null 2>&1; then
    echo "shellcheck is required but not installed" >&2
    exit 1
  fi
  for _vss_sh in "$REPO_DIR/install.sh" "$REPO_DIR/dot-claude/hooks/"*.sh \
                 "$REPO_DIR/bin/"*.sh "$REPO_DIR/bin/harness/"*.sh; do
    [ -f "$_vss_sh" ] || continue
    case "$_vss_sh" in
      */common.sh) _check_shell "$_vss_sh" 0 ;;
      *) _check_shell "$_vss_sh" 1 ;;
    esac
  done
  for _vss_lib in "$REPO_DIR/bin/lib/"*.sh; do
    [ -f "$_vss_lib" ] || continue
    _check_shell "$_vss_lib" 0
  done
}

_validate_markdown_files() {
  for _vmf_md in "$REPO_DIR/README.md" "$REPO_DIR/core/"*.md "$REPO_DIR/overlays/"*.md \
                 "$REPO_DIR/docs/"*.md "$REPO_DIR/skills/"*/*.md \
                 "$REPO_DIR/dot-claude/agents/"*.md "$REPO_DIR/dot-claude/commands/"*.md; do
    [ -f "$_vmf_md" ] || continue
    _check_markdown "$_vmf_md"
  done
}

_validate_frontmatter() {
  for _vf_agent in "$REPO_DIR/dot-claude/agents/"*.md; do
    [ -f "$_vf_agent" ] || continue
    "$REPO_DIR/bin/check/frontmatter.py" "$_vf_agent" agent
  done
  for _vf_cmd in "$REPO_DIR/dot-claude/commands/"*.md; do
    [ -f "$_vf_cmd" ] || continue
    "$REPO_DIR/bin/check/frontmatter.py" "$_vf_cmd" command
  done
  for _vf_skill_dir in "$REPO_DIR/skills/"*/; do
    if [ ! -f "${_vf_skill_dir}SKILL.md" ]; then
      echo "Skill directory lacks SKILL.md: $_vf_skill_dir" >&2
      exit 1
    fi
    "$REPO_DIR/bin/check/frontmatter.py" "${_vf_skill_dir}SKILL.md" skill
  done
}

_validate_harness_build() {
  _vhb_overlay="$1"
  _vhb_artifact="$2"
  if [ ! -e "$REPO_DIR/overlays/$_vhb_overlay" ]; then
    echo "Missing overlay in repo: $_vhb_overlay" >&2
    exit 1
  fi
  _check_build "$_vhb_overlay" "$REPO_DIR/$_vhb_artifact"
}

_validate_harnesses_and_builds() {
  _as_each_table_row "$REPO_DIR/harnesses" _validate_harness_build
}

_validate_python_scripts() {
  if ! command -v ruff >/dev/null 2>&1; then
    echo "ruff is required but not installed" >&2
    exit 1
  fi
  ruff check "$REPO_DIR/bin" "$REPO_DIR/dot-claude/hooks"
  for _vps_py in "$REPO_DIR/bin/"*.py "$REPO_DIR/bin/check/"*.py "$REPO_DIR/bin/harness/"*.py \
                 "$REPO_DIR/bin/usagelib/"*.py "$REPO_DIR/dot-claude/hooks/"*.py; do
    [ -f "$_vps_py" ] || continue
    case "$_vps_py" in
      */schema.py | */help_output.py | */helpfmt.py | */usagelib/*.py) ;;
      *)
        if [ ! -x "$_vps_py" ]; then
          echo "Script is not executable: $_vps_py" >&2
          exit 1
        fi
        ;;
    esac
    python3 -m py_compile "$_vps_py"
  done
  for _vps_test in "$REPO_DIR/bin/check/"*_test.py; do
    [ -f "$_vps_test" ] || continue
    "$_vps_test"
  done
}

_olf_grep_shell() {
  _ogs_pattern="$1"
  for _ogs_sh in "$REPO_DIR/install.sh" "$REPO_DIR/dot-claude/hooks/"*.sh "$REPO_DIR/bin/"*.sh \
                 "$REPO_DIR/bin/harness/"*.sh "$REPO_DIR/bin/lib/"*.sh; do
    [ -f "$_ogs_sh" ] || continue
    _ogs_rc=0
    _ogs_out=$(grep -nE -- "$_ogs_pattern" "$_ogs_sh") || _ogs_rc=$?
    if [ "$_ogs_rc" -gt 1 ]; then
      echo "grep failed on $_ogs_sh" >&2
      exit 1
    fi
    [ -z "$_ogs_out" ] || printf '%s\n' "$_ogs_out" | sed "s|^|${_ogs_sh#"$REPO_DIR"/}:|"
  done
}

_olf_report() {
  _or_label="$1"
  _or_hits="$2"
  [ -n "$_or_hits" ] || return 0
  printf '%s:\n%s\n' "$_or_label" "$_or_hits" >&2
  return 1
}

_olf_python_in_shell() {
  # An interpreter given -c, "-" or a here-document, or a variable command given " - " plus a here-document.
  _opis_hits=$(_olf_grep_shell '(^|[^[:alnum:]_])python3?([[:space:]]+-[A-Za-z]+)*[[:space:]]+-(c|[[:space:]]|$)|(^|[^[:alnum:]_])python3?[[:space:]][^|;&]*<<|\$\{?[A-Za-z_]+\}?"?[[:space:]]+-[[:space:]].*<<')
  _olf_report "Python inside a shell file (move it to a .py file)" "$_opis_hits"
}

_olf_multiline_program() {
  # A jq or awk command whose single-quoted program does not close on its line.
  _omp_hits=$(_olf_grep_shell "^[[:space:]]*([^#[:space:]].*[[:space:]])?(jq|awk)[[:space:]][^']*'([^']*'[^']*')*[^']*\$")
  _olf_report "Multi-line jq or awk program (move it to a file run with -f)" "$_omp_hits"
}

_olf_settings_shell_compound() {
  _osc_rc=0
  _osc_hits=$(grep -nE '(^|[^[:alnum:]_])sh -c' "$REPO_DIR/dot-claude/settings.json") || _osc_rc=$?
  if [ "$_osc_rc" -gt 1 ]; then
    echo "grep failed on dot-claude/settings.json" >&2
    exit 1
  fi
  _olf_report "sh -c in dot-claude/settings.json (move it to a hook script)" "$_osc_hits"
}

_validate_one_language_per_file() {
  _vol_failed=0
  _olf_python_in_shell || _vol_failed=1
  _olf_multiline_program || _vol_failed=1
  _olf_settings_shell_compound || _vol_failed=1
  [ "$_vol_failed" -eq 0 ] || exit 1
}

_validate_links_table() {
  while IFS=' ' read -r _vlt_target _vlt_path || [ -n "$_vlt_target" ]; do
    case "$_vlt_target" in
      "" | \#*) continue ;;
    esac
    if [ -z "$_vlt_path" ]; then
      echo "Malformed links entry (missing destination): $_vlt_target" >&2
      exit 1
    fi
    if [ ! -e "$REPO_DIR/$_vlt_target" ]; then
      echo "Missing target in repo: $_vlt_target" >&2
      exit 1
    fi
  done <"$REPO_DIR/links"
}

_check_web_ui_require() {
  if ! command -v node >/dev/null 2>&1; then
    echo "node is required for the web UI verification test but not installed" >&2
    exit 1
  fi
  if [ ! -d "$REPO_DIR/node_modules/playwright" ]; then
    echo "node_modules/playwright is missing: run npm ci and npx playwright install chromium" >&2
    exit 1
  fi
}

_check_web_ui_run() {
  _cwr_want="$1"
  _cwr_out="$2"
  shift 2
  _cwr_rc=0
  "$@" >"$_cwr_out" 2>&1 || _cwr_rc=$?
  if [ "$_cwr_rc" -ne "$_cwr_want" ]; then
    echo "Web UI check failed: '$*' exited $_cwr_rc, expected $_cwr_want:" >&2
    cat "$_cwr_out" >&2
    exit 1
  fi
}

_check_web_ui_expect() {
  _cwe_out="$1"
  _cwe_pattern="$2"
  if ! grep -q -- "$_cwe_pattern" "$_cwe_out"; then
    echo "Web UI check failed: output lacks '$_cwe_pattern':" >&2
    cat "$_cwe_out" >&2
    exit 1
  fi
}

_check_web_ui_reject() {
  _cwj_out="$1"
  _cwj_pattern="$2"
  if grep -q -- "$_cwj_pattern" "$_cwj_out"; then
    echo "Web UI check failed: output has '$_cwj_pattern':" >&2
    cat "$_cwj_out" >&2
    exit 1
  fi
}

_check_web_ui_help_width() {
  _cwh_long=$(awk 'length($0) > 40' "$1")
  if [ -n "$_cwh_long" ]; then
    echo "verify.mjs --help has lines over 40 characters:" >&2
    echo "$_cwh_long" >&2
    exit 1
  fi
}

_check_web_ui_verify() {
  _check_web_ui_require
  _cwv_dir=$(_check_mktemp_dir "agent-settings-web-ui")
  trap '_check_cleanup_dir "$_cwv_dir"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  _cwv_verify="$REPO_DIR/skills/web-ui/scripts/verify.mjs"
  _cwv_fixtures="$REPO_DIR/bin/check/fixtures/web-ui"
  _cwv_out="$_cwv_dir/out.txt"

  _check_web_ui_run 0 "$_cwv_out" node "$_cwv_verify" "$_cwv_fixtures/clean.html" --out "$_cwv_dir/clean"

  _check_web_ui_run 1 "$_cwv_out" node "$_cwv_verify" "$_cwv_fixtures/defects.html" --out "$_cwv_dir/defects"
  _check_web_ui_expect "$_cwv_out" 'overflow: div.card'
  _check_web_ui_expect "$_cwv_out" 'overflow: div.clipped'
  _check_web_ui_expect "$_cwv_out" 'target: button\.icon'
  _check_web_ui_expect "$_cwv_out" 'axe: label.*#q'
  _check_web_ui_expect "$_cwv_out" ' 320 overflow:'
  _check_web_ui_reject "$_cwv_out" ' 1280 overflow:'
  _check_web_ui_expect "$_cwv_out" ' 320 target: button\.icon'
  _check_web_ui_expect "$_cwv_out" ' 768 target: button\.icon'
  _check_web_ui_reject "$_cwv_out" ' 1280 target:'

  _check_web_ui_run 1 "$_cwv_out" node "$_cwv_verify" "$_cwv_fixtures/no-viewport.html" \
    --widths 320 --themes light --out "$_cwv_dir/no-viewport"
  _check_web_ui_expect "$_cwv_out" ' 320 viewport:'

  _check_web_ui_run 0 "$_cwv_out" node "$REPO_DIR/skills/web-ui/scripts/contrast.mjs" '#000' '#fff'
  _check_web_ui_expect "$_cwv_out" '^21\.00$'

  _check_web_ui_run 2 "$_cwv_out" node "$_cwv_verify" localhost:3000
  _check_web_ui_expect "$_cwv_out" 'http'

  _check_web_ui_run 0 "$_cwv_out" node "$_cwv_verify" --help
  _check_web_ui_help_width "$_cwv_out"

  _check_cleanup_dir "$_cwv_dir"
  trap - EXIT INT TERM
}

main() {
  _main_dir=$(cd -P -- "$(dirname "$0")/.." && pwd -P)
  readonly REPO_DIR="$_main_dir"
  # shellcheck source=bin/lib/common.sh
  . "$REPO_DIR/bin/lib/common.sh"

  echo "Validating shell scripts..."
  _validate_shell_scripts

  echo "Validating workflow runners..."
  _check_workflow_runners

  echo "Validating markdown formatting..."
  _validate_markdown_files

  echo "Validating README against tracked files..."
  "$REPO_DIR/bin/check/readme.py" "$REPO_DIR"

  echo "Validating JSON configs..."
  "$REPO_DIR/bin/check/settings.py" "$REPO_DIR/dot-claude/settings.json"

  echo "Validating subagent, command, and skill frontmatter..."
  _validate_frontmatter

  echo "Validating table file whitespace..."
  for _main_table in links harnesses; do
    _check_table_whitespace "$REPO_DIR/$_main_table"
  done

  echo "Validating harnesses and build artifacts..."
  _validate_harnesses_and_builds

  echo "Validating one language per file..."
  _validate_one_language_per_file

  echo "Validating Python scripts..."
  _validate_python_scripts

  echo "Validating symlink targets in links..."
  _validate_links_table

  echo "Running hermetic install and hook tests..."
  _check_install_hermetic

  echo "Running web UI verification script test..."
  _check_web_ui_verify

  echo "Running Claude Code harness test..."
  "$REPO_DIR/bin/harness/run.sh" claude-code

  echo "All checks passed."
}

main "$@"
