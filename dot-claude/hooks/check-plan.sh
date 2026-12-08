#!/bin/sh
# PostToolUse hook: run `pentimento hook` synchronously so its frontmatter writes
# land before the check below reads the plan, then warn when a plan file just
# written or edited fails `pentimento check`, or when the write ticks a
# `## Progress` item that cites no evidence. PostToolUse cannot block, but
# exiting 2 surfaces stderr to the agent even though the tool already ran.
set -eu

_plan_inspect() {
  _plan_inspect_payload="$1"
  _plan_inspect_dir="$2"
  printf '%s' "$_plan_inspect_payload" | python3 "$(dirname "$0")/plan_inspect.py" "$_plan_inspect_dir"
}

_plan_parent() {
  _plan_parent_bin="$1"
  _plan_parent_stem="$2"
  _plan_parent_rc=0
  _plan_parent_list=$("$_plan_parent_bin" list --format tsv --color never) || _plan_parent_rc=$?
  if [ "$_plan_parent_rc" -ne 0 ]; then
    echo "check-plan.sh: pentimento list failed (exit $_plan_parent_rc)" >&2
    exit 1
  fi
  printf '%s\n' "$_plan_parent_list" |
    PLAN_ID="$_plan_parent_stem" awk -F '\t' -f "$(dirname "$0")/plan-parent.awk"
}

_plan_check_findings() {
  _pcf_bin="$1"
  _pcf_stem="$2"
  _pcf_parent="$3"
  # underived-project is transient by design: `pentimento hook` above already
  # derived it for the plan just touched, but a parent plan not touched this
  # session keeps it missing until the SessionEnd backfill runs. Likewise
  # status-behind-progress can persist on the plan just touched, since `hook`
  # caps status at partial and only the SessionEnd backfill can raise it to
  # complete. pin-diverged is the operator's statement, not the agent's to fix
  # -- flagging it here would push an agent toward `backfill --rederive`,
  # exactly the loop `pinned` exists to break.
  _pcf_rc=0
  _pcf_check=$("$_pcf_bin" check --format tsv --color never) || _pcf_rc=$?
  if [ "$_pcf_rc" -gt 1 ]; then
    echo "check-plan.sh: pentimento check failed (exit $_pcf_rc)" >&2
    exit 1
  fi
  printf '%s\n' "$_pcf_check" |
    PLAN_ID="$_pcf_stem" PLAN_PARENT="$_pcf_parent" awk -F '\t' -f "$(dirname "$0")/plan-findings.awk"
}

_plan_run_pentimento_hook() {
  _prph_bin="$1"
  _prph_payload="$2"
  _prph_rc=0
  printf '%s' "$_prph_payload" | "$_prph_bin" hook >/dev/null || _prph_rc=$?
  if [ "$_prph_rc" -ne 0 ]; then
    echo "check-plan.sh: pentimento hook failed (exit $_prph_rc)" >&2
    exit 1
  fi
}

_plan_unevidenced_findings() {
  _puf_stem="$1"
  _puf_ticks="$2"
  printf '%s\n' "$_puf_ticks" |
    PLAN_ID="$_puf_stem" awk '{ print ENVIRON["PLAN_ID"] ": unevidenced-tick (cite a commit, #number, or command): " $0 }'
}

_plan_all_findings() {
  _paf_bin="$1"
  _paf_stem="$2"
  _paf_ticks="$3"
  _paf_parent=$(_plan_parent "$_paf_bin" "$_paf_stem")
  _paf_findings=$(_plan_check_findings "$_paf_bin" "$_paf_stem" "$_paf_parent")
  if [ -n "$_paf_ticks" ]; then
    _paf_ticked=$(_plan_unevidenced_findings "$_paf_stem" "$_paf_ticks")
    _paf_findings="${_paf_findings:+$_paf_findings
}$_paf_ticked"
  fi
  printf '%s' "$_paf_findings"
}

_plan_report() {
  _pr_bin="$1"
  _pr_payload="$2"
  _pr_plans_dir="${AGENT_PLANS_DIR:-$HOME/.claude/plans}"
  _pr_plans_dir="${_pr_plans_dir%/}"
  _pr_inspect=$(_plan_inspect "$_pr_payload" "$_pr_plans_dir")
  [ -n "$_pr_inspect" ] || return 0

  _pr_path=$(printf '%s\n' "$_pr_inspect" | awk -F '\t' '$1 == "PATH" { print substr($0, 6); exit }')
  [ -n "$_pr_path" ] || return 0

  _pr_stem=$(basename "$_pr_path")
  _pr_stem="${_pr_stem%.md}"
  _pr_ticks=$(printf '%s\n' "$_pr_inspect" | awk -F '\t' '$1 == "TICK" { print substr($0, 6) }')
  _pr_findings=$(_plan_all_findings "$_pr_bin" "$_pr_stem" "$_pr_ticks")
  [ -n "$_pr_findings" ] || return 0

  printf '%s\n' "$_pr_findings" >&2
  exit 2
}

main() {
  _main_payload=$(cat)
  _main_pentimento="$HOME/.local/bin/pentimento"
  [ -x "$_main_pentimento" ] || exit 0
  _plan_run_pentimento_hook "$_main_pentimento" "$_main_payload"
  _plan_report "$_main_pentimento" "$_main_payload"
}

main "$@"
