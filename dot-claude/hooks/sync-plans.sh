#!/bin/sh
# SessionStart, SessionEnd, and Antigravity Stop hook: archives Antigravity plans into the
# plans repository, commits it, pulls, pushes, and syncs Claude Code memory through it.
# Prints one timestamped outcome line.
set -eu

readonly PLANS_DIR="${AGENT_PLANS_DIR:-$HOME/.claude/plans}"
readonly PENTIMENTO_BIN="$HOME/.local/bin/pentimento"
readonly SYNC_NAME=sync-plans
readonly LOCK_FILE="$PLANS_DIR/.git/sync-plans.lock"

# Exits 0 when there is no checkout and no plans repository is configured.
_sync_require_repo() {
  # `git add -A` stages a whole work tree, so an enclosing repository must not count.
  [ ! -e "$PLANS_DIR/.git" ] || return 0
  _srr_remote=$(_as_plans_remote) || _as_sync_fail "cannot read the config table"
  if [ -z "$_srr_remote" ]; then
    _as_sync_log "no plans repository configured; skipped"
    exit 0
  fi
  _as_sync_fail "$PLANS_DIR is not a git repository; clone your plans repository into it"
}

# A commit during an unfinished rebase or merge records conflict markers.
_sync_require_settled() {
  if ! git -C "$PLANS_DIR" symbolic-ref --quiet HEAD >/dev/null ||
    git -C "$PLANS_DIR" rev-parse --quiet --verify MERGE_HEAD >/dev/null ||
    git -C "$PLANS_DIR" rev-parse --quiet --verify CHERRY_PICK_HEAD >/dev/null ||
    [ -n "$(git -C "$PLANS_DIR" ls-files -u)" ]; then
    _as_sync_fail "$PLANS_DIR has a detached HEAD, a merge or cherry-pick, or unmerged paths; resolve it by hand"
  fi
}

_sync_mirror_antigravity() {
  if [ ! -x "$PENTIMENTO_BIN" ]; then
    _as_sync_log "note: pentimento not found at $PENTIMENTO_BIN; skipping the Antigravity archive" >&2
    return 0
  fi
  AGENT_PLANS_DIR="$PLANS_DIR" "$PENTIMENTO_BIN" archive >/dev/null
}

# Prints "committed" if it made a commit.
_sync_commit() {
  git -C "$PLANS_DIR" add -A || _as_sync_fail "git add failed; the next run retries"
  if ! git -C "$PLANS_DIR" diff --cached --quiet; then
    git -C "$PLANS_DIR" commit --quiet -m "Add new/updated plans" >&2 ||
      _as_sync_fail "git commit failed; the next run retries"
    printf 'committed'
  fi
}

# Pulls even with nothing to push, so a machine with no local commits still receives
# other machines' plans.
_sync_pull() {
  # --no-autostash: reapplying a stash can write conflict markers into a plan and
  # still exit 0. A plan written since the commit fails the pull instead.
  if ! git -C "$PLANS_DIR" pull --rebase --no-autostash --quiet >&2; then
    # No rebase is in progress when the fetch itself failed, as it does offline.
    git -C "$PLANS_DIR" rebase --abort >/dev/null 2>&1 || :
    _as_sync_fail "git pull failed; local commits wait for the next run (on a conflict, pull by hand)"
  fi
}

# Prints "pushed" if it pushed.
_sync_push() {
  _sp_ahead=$(git -C "$PLANS_DIR" rev-list --count '@{u}..HEAD')
  if [ "$_sp_ahead" -gt 0 ]; then
    git -C "$PLANS_DIR" push --quiet >&2 ||
      _as_sync_fail "git push failed; local commits wait for the next run"
    printf 'pushed'
  fi
}

# Sets SYNCED_MEMORY if memory pushed a commit.
_sync_memory() {
  _sm_head=$(git -C "$PLANS_DIR" rev-parse HEAD)
  _mem_sync "$PLANS_DIR" >&2
  if [ -n "$MEM_PUSH_FAILED" ]; then
    _as_sync_fail "git push of memory failed; the next run retries"
  fi
  if [ -n "$MEM_NOTE" ]; then
    _as_sync_log "note: $MEM_NOTE" >&2
  fi
  if [ "$(git -C "$PLANS_DIR" rev-parse HEAD)" != "$_sm_head" ]; then
    SYNCED_MEMORY="synced memory"
  fi
}

_sync_install_traps() {
  trap _as_sync_on_exit EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

_sync_guard() {
  _sync_require_repo
  # One run at a time, because a failed pull aborts whatever rebase it finds.
  _as_sync_lock
  _sync_require_settled
  # A background hook has nobody to answer a prompt.
  _as_unattended_git_env "$PLANS_DIR"
}

# Read after the pull, which rewrites the hash when it rebases.
_sync_commit_label() {
  [ -n "$1" ] || return 0
  _scl_hash=$(git -C "$PLANS_DIR" rev-parse --short HEAD)
  printf 'committed %s' "$_scl_hash"
}

# Args: commit label, memory label, push label.
_sync_outcome() {
  _so_outcome="$1${2:+${1:+, }$2}"
  _so_push="$3"
  if [ -n "$2" ]; then
    _so_push=pushed
  fi
  printf '%s' "${_so_outcome:-no changes}${_so_push:+, $_so_push}"
}

_sync_report() {
  if [ "$1" -ne 0 ]; then
    _as_sync_fail "pentimento archive failed (exit $1); $2; the next run retries it"
  fi
  _as_sync_log "$2"
}

_sync_run() {
  _sr_rc=0
  _sync_mirror_antigravity || _sr_rc=$?
  _sr_commit=$(_sync_commit)
  _sync_pull
  _sr_commit=$(_sync_commit_label "$_sr_commit")
  # Plans are pushed before memory, so a memory failure cannot hold them back.
  _sr_push=$(_sync_push)
  SYNCED_MEMORY=""
  _sync_memory
  _sr_outcome=$(_sync_outcome "$_sr_commit" "$SYNCED_MEMORY" "$_sr_push")
  _sync_report "$_sr_rc" "$_sr_outcome"
}

main() {
  _main_repo=$(cd -P -- "$(dirname "$0")/../.." && pwd -P)
  # shellcheck source=bin/lib/common.sh
  . "$_main_repo/bin/lib/common.sh"
  # shellcheck source=bin/lib/memory.sh
  . "$_main_repo/bin/lib/memory.sh"
  _sync_install_traps
  _sync_guard
  _sync_run
}

main "$@"
