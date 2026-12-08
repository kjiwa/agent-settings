#!/bin/sh
# SessionEnd hook: backfill plan frontmatter, then sync the plans repository. A backfill
# failure must not stop the sync.
set -eu

_session_backfill() {
  "$HOME/.local/bin/pentimento" backfill >>"$HOME/.claude/pentimento-backfill.log" 2>&1
}

main() {
  _session_backfill || :
  "$(dirname "$0")/sync-plans.sh"
}

main "$@"
