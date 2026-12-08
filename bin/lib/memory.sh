#!/bin/sh
# shellcheck disable=SC2034 # MEM_NOTE and MEM_PUSH_FAILED are read by sync-plans.sh
# Two-way sync of Claude Code auto memory with the plans checkout, sourced by
# dot-claude/hooks/sync-plans.sh. Git does the merging: what this machine's memory holds
# is committed on top of what it held after its last sync (refs/memory/synced) and
# cherry-picked onto HEAD, and local memory changes only once the remote has the result.
# A project's memory lives in memory/<key>, its
# ~/.claude/projects directory name without the home prefix, so checkouts at the same
# path under home share it across machines.
#
# MEM_NOTE reports a conflict and MEM_PUSH_FAILED a rejected push.
#
# Functions that print a value chain with && because set -e does not reliably reach
# command substitutions, and a partial tree would read as deletions.

_mem_git() {
  git -C "$MEM_REPO" "$@"
}

_mem_index_git() {
  GIT_INDEX_FILE="$MEM_INDEX" git -C "$MEM_REPO" "$@"
}

# Runs git with directory $1 as the work tree, against the scratch index.
_mem_dir_git() {
  _mdg_dir="$1"
  shift
  GIT_INDEX_FILE="$MEM_INDEX" git -C "$_mdg_dir" --git-dir="$MEM_GIT_DIR" --work-tree=. "$@"
}

_mem_init() {
  readonly MEM_REPO="$1"
  readonly MEM_PROJECTS="$HOME/.claude/projects"
  MEM_PREFIX="$(printf '%s' "$HOME" | tr -c 'A-Za-z0-9' '-')-"
  MEM_GIT_DIR=$(_mem_git rev-parse --absolute-git-dir)
  MEM_EMPTY_TREE=$(_mem_git hash-object -t tree /dev/null)
  readonly MEM_PREFIX MEM_GIT_DIR MEM_EMPTY_TREE
  readonly MEM_INDEX="$MEM_GIT_DIR/memory-sync.index"
  # "<key> <tree>" lines: local memory as read, and keys left alone by the restore.
  readonly MEM_CAPTURED="$MEM_GIT_DIR/memory-sync.captured"
  readonly MEM_KEPT="$MEM_GIT_DIR/memory-sync.kept"
  MEM_NOTE=""
  MEM_PUSH_FAILED=""
}

_mem_local_dir() {
  printf '%s/%s%s/memory\n' "$MEM_PROJECTS" "$MEM_PREFIX" "$1"
}

# Prints the tree of directory $1, empty if absent, leaving the index describing it.
# Forced, because a file left out by an ignore rule would read as deleted.
_mem_dir_tree() {
  rm -f "$MEM_INDEX" &&
    if [ -d "$1" ]; then
      _mem_dir_git "$1" add -A -f -- . ':(exclude,glob)**/.DS_Store'
    fi &&
    _mem_index_git write-tree
}

# Prints the tree of memory/$2 in commit $1, or the empty tree.
_mem_subtree() {
  _mem_git rev-parse --quiet --verify "$1:memory/$2" || printf '%s\n' "$MEM_EMPTY_TREE"
}

# Prints the tree of commit $1 with memory/<key> replaced for each line of file $2.
_mem_overlay() {
  rm -f "$MEM_INDEX" && _mem_index_git read-tree "$1" || return 1
  while read -r _mo_key _mo_tree; do
    _mem_index_git rm -r --cached -f -q --ignore-unmatch -- "memory/$_mo_key" &&
      _mem_index_git read-tree --prefix="memory/$_mo_key/" "$_mo_tree" || return 1
  done <"$2"
  _mem_index_git write-tree
}

# Prints a commit of tree $1 on parent $2.
_mem_commit() {
  _mem_git commit-tree "$1" -p "$2" -m "Sync memory"
}

_mem_synced() {
  _mem_git rev-parse --quiet --verify refs/memory/synced
}

_mem_base() {
  _mem_synced || _mem_git commit-tree "$MEM_EMPTY_TREE" -m "Empty memory"
}

_mem_capture() {
  : >"$MEM_CAPTURED"
  for _mc_dir in "$MEM_PROJECTS/$MEM_PREFIX"*/memory; do
    if [ -d "$_mc_dir" ]; then
      _mc_key=${_mc_dir%/memory}
      _mc_tree=$(_mem_dir_tree "$_mc_dir")
      printf '%s %s\n' "${_mc_key#"$MEM_PROJECTS/$MEM_PREFIX"}" "$_mc_tree" >>"$MEM_CAPTURED"
    fi
  done
}

# MEMORY.md is an index of one line per memory, so both sides' lines are kept.
_mem_ensure_attributes() {
  if [ ! -f "$MEM_REPO/memory/.gitattributes" ]; then
    mkdir -p "$MEM_REPO/memory"
    printf '*/MEMORY.md merge=union\n' >"$MEM_REPO/memory/.gitattributes"
    _mem_git add memory/.gitattributes
    _mem_git commit --quiet -m "Merge memory indexes by union" -- memory/.gitattributes
  fi
}

# Rename detection would pair similar files of different projects.
_mem_cherry_pick() {
  _mem_git cherry-pick -X no-renames "$@" >/dev/null 2>&1
}

# Ends a cherry-pick that stopped for another reason than a conflict. It is skipped if it is
# empty, because HEAD already holds every change, and aborted otherwise, as when committing
# failed; returns 1 then. Nothing is left in progress either way.
_mem_skip_empty_pick() {
  if _mem_git rev-parse --quiet --verify CHERRY_PICK_HEAD >/dev/null &&
    [ -z "$(_mem_git ls-files -u)" ] && _mem_git diff --cached --quiet; then
    _mem_git cherry-pick --skip >/dev/null
    return 0
  fi
  _mem_git cherry-pick --abort >/dev/null 2>&1 || :
  return 1
}

# Applies conflicting commit $1, taking side $2 of each conflicting hunk. A file modified
# on one side and deleted on the other is kept.
_mem_apply_side() {
  if _mem_cherry_pick -X "$2" "$1"; then
    return 0
  fi
  _mem_git rev-parse --quiet --verify CHERRY_PICK_HEAD >/dev/null || return 1
  _mem_git add -A -- memory || {
    _mem_git cherry-pick --abort >/dev/null 2>&1 || :
    return 1
  }
  if _mem_git diff --cached --quiet; then
    _mem_skip_empty_pick
  else
    _mem_git -c core.editor=true cherry-pick --continue >/dev/null || {
      _mem_git cherry-pick --abort >/dev/null 2>&1 || :
      return 1
    }
  fi
}

# Keeps the version that lost a conflict reachable and names it. $1 is the snapshot,
# $2 the winning side, $3 the HEAD it was applied to.
_mem_note_conflict() {
  if [ "$2" = theirs ]; then
    MEM_NOTE="memory changed here and elsewhere; kept this machine's version (other in $(_mem_git rev-parse --short "$3"))"
  else
    _mem_git update-ref refs/memory/overridden "$1"
    MEM_NOTE="memory never synced from here differs; kept the shared version (this machine's in $(_mem_git rev-parse --short "$1"))"
  fi
}

# Args: $1=snapshot commit, $2=side that wins a conflict (theirs is this machine's).
_mem_apply() {
  if [ "$(_mem_git rev-parse "$1^{tree}")" = "$(_mem_git rev-parse "$1^^{tree}")" ] ||
    _mem_cherry_pick "$1"; then
    return 0
  fi
  if [ -z "$(_mem_git ls-files -u)" ]; then
    _mem_skip_empty_pick
    return
  fi
  _ma_head=$(_mem_git rev-parse HEAD)
  _mem_git cherry-pick --abort
  _mem_apply_side "$1" "$2"
  _mem_note_conflict "$1" "$2" "$_ma_head"
}

# Pushes what was applied on top of commit $1, or drops it so the next run redoes the merge.
_mem_publish() {
  if [ "$(_mem_git rev-parse HEAD)" = "$1" ] || _mem_git push --quiet >&2; then
    return 0
  fi
  _mem_git reset --quiet --keep "$1"
  MEM_PUSH_FAILED=yes
  return 1
}

# Brings the local memory of key $1 to HEAD, unless it changed since it was captured.
_mem_restore_key() {
  _mrk_dir=$(_mem_local_dir "$1")
  _mrk_captured=$(sed -n "s/^$1 //p" "$MEM_CAPTURED")
  _mrk_captured=${_mrk_captured:-$MEM_EMPTY_TREE}
  _mrk_want=$(_mem_subtree HEAD "$1")
  _mrk_now=$(_mem_dir_tree "$_mrk_dir")
  if [ "$_mrk_now" != "$_mrk_captured" ]; then
    printf '%s %s\n' "$1" "$_mrk_captured" >>"$MEM_KEPT"
  elif [ "$_mrk_now" != "$_mrk_want" ]; then
    mkdir -p "$_mrk_dir"
    _mem_dir_git "$_mrk_dir" read-tree -m -u "$_mrk_now" "$_mrk_want"
  fi
}

_mem_restore() {
  : >"$MEM_KEPT"
  _mr_keys=$({
    _mem_git ls-tree -d --name-only HEAD memory/ | sed 's|^memory/||'
    cut -d ' ' -f 1 "$MEM_CAPTURED"
  } | sort -u)
  # Keys hold only letters, digits, and hyphens.
  for _mr_key in $_mr_keys; do
    _mem_restore_key "$_mr_key"
  done
}

# A key left alone keeps its captured state, so the next run still sees its changes.
_mem_record() {
  _mrec_commit=$(_mem_git rev-parse HEAD)
  if [ -s "$MEM_KEPT" ]; then
    _mrec_tree=$(_mem_overlay HEAD "$MEM_KEPT")
    _mrec_commit=$(_mem_commit "$_mrec_tree" "$_mrec_commit")
  fi
  _mem_git update-ref refs/memory/synced "$_mrec_commit"
}

# Syncs local memory with plans repository $1, which must be clean and level with its
# upstream.
_mem_sync() {
  _mem_init "$1"
  _mem_capture
  # Without a record of the last sync, local files may be stale copies.
  _ms_side=ours
  if _mem_synced >/dev/null; then
    _ms_side=theirs
  fi
  _ms_base=$(_mem_base)
  _ms_tree=$(_mem_overlay "$_ms_base" "$MEM_CAPTURED")
  if [ "$_ms_tree" = "$(_mem_git rev-parse "$_ms_base^{tree}")" ] &&
    ! _mem_git rev-parse --quiet --verify HEAD:memory >/dev/null; then
    return 0
  fi
  _ms_head=$(_mem_git rev-parse HEAD)
  _mem_ensure_attributes
  _ms_snapshot=$(_mem_commit "$_ms_tree" "$_ms_base")
  _mem_apply "$_ms_snapshot" "$_ms_side"
  if _mem_publish "$_ms_head"; then
    _mem_restore
    _mem_record
  fi
}
