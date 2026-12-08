#!/bin/sh
# PreToolUse hook (matcher: Bash): deny GitHub writes to repository settings
# that the repository named by `github-settings-repo` (owner/name) in the config
# table owns, unless the session's project is named after it. The denial reason
# tells the agent to check that repo first. Inert when the key is unset. While the
# table cannot be read, denies the same writes in every project.
# Covers `gh repo create|edit|rename|archive|unarchive|delete|deploy-key
# add|delete` and writing `gh api` calls to the repository, its access grants,
# rulesets, branch protection, Pages, topics, security toggles, Actions
# permissions, watches and transfer endpoints. GraphQL, the web UI and scripts
# that call the API themselves are not seen.
set -eu

_guard_decision() {
  _guard_decision_payload="$1"
  _guard_decision_project="$2"
  _guard_decision_repo="$3"
  _guard_decision_unreadable="$4"
  printf '%s' "$_guard_decision_payload" |
    GUARD_PROJECT="$_guard_decision_project" GUARD_SETTINGS_REPO="$_guard_decision_repo" \
      GUARD_UNREADABLE_CONFIG="$_guard_decision_unreadable" \
      python3 "$(dirname "$0")/guard_github.py"
}

main() {
  _main_payload=$(cat)
  case "$_main_payload" in
    *gh*) ;;
    *) exit 0 ;;
  esac
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  _main_unreadable=""
  if ! _main_settings_repo=$(_as_config_get github-settings-repo); then
    _main_unreadable="$(_as_config_dir)/config"
  elif [ -z "$_main_settings_repo" ]; then
    exit 0
  fi
  _guard_decision "$_main_payload" "${CLAUDE_PROJECT_DIR:-}" "$_main_settings_repo" "$_main_unreadable"
}

main "$@"
