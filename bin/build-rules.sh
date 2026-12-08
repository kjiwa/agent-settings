#!/bin/sh
# Prints core/working-agreement.md, a blank line, and the given overlay to
# stdout. Shared by install.sh, bin/check.sh, and dot-claude/hooks/check-links.sh
# so the build, staleness-check, and hermetic-rebuild passes can't drift apart.
set -eu

main() {
  _main_overlay="${1:?usage: build-rules.sh OVERLAY}"
  _main_dir=$(cd -P -- "$(dirname "$0")/.." && pwd -P)
  cat "$_main_dir/core/working-agreement.md"
  echo
  cat "$_main_dir/overlays/$_main_overlay"
}

main "$@"
