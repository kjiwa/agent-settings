#!/usr/bin/env python3
"""Print the Stop-hook decision that nudges once when a completed child plan's parent was not updated.

Usage: antigravity_stop_nudge.py <conversation-id> <marker-dir> <plan-paths>   (pentimento list JSON on stdin)

<plan-paths> is newline-separated. Prints "{}" when there is nothing to nudge.
"""
import json
import os
import re
import sys
from datetime import datetime


def index_plans(plans):
    by_id = {p.get("id"): p for p in plans if isinstance(p, dict) and p.get("id")}
    by_path = {
        os.path.realpath(p["path"]): p
        for p in plans
        if isinstance(p, dict) and isinstance(p.get("path"), str)
    }
    return by_id, by_path


def stale_parent_id(child, by_id):
    parent_id = child.get("parent")
    started = child.get("started")
    if not isinstance(parent_id, str) or not parent_id or not isinstance(started, str) or not started:
        return None
    parent = by_id.get(parent_id)
    parent_path = parent.get("path") if parent else None
    if not isinstance(parent_path, str) or not parent_path:
        return None
    try:
        parent_mtime = os.path.getmtime(parent_path)
        child_started = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()  # noqa: FURB162 -- the system python3 Antigravity runs is older than 3.11, which rejects a trailing Z
    except (OSError, ValueError):
        return None
    return parent_id if parent_mtime < child_started else None


def claim_marker(conv_id, child, parent_id, tmp_dir):
    safe_conv = re.sub(r"[^A-Za-z0-9._-]", "_", conv_id or "default")
    safe_plan = re.sub(r"[^A-Za-z0-9._-]", "_", child.get("id") or "plan")
    marker = os.path.join(tmp_dir, f"agent-settings-stop-nudge-{safe_conv}-{safe_plan}")
    if os.path.exists(marker):
        return False
    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write(parent_id + "\n")
    except OSError:
        return False
    return True


def nudge_decision(child_id, parent_id):
    return json.dumps(
        {
            "decision": "continue",
            "reason": (
                f"Child plan {child_id} is complete, but parent plan {parent_id} "
                "was not updated in this session. Tick the completed item in the "
                "parent plan's Progress with evidence and record relevant "
                "findings before finishing."
            ),
        }
    )


def main():
    conv_id = sys.argv[1]
    tmp_dir = sys.argv[2]
    plan_paths = {os.path.realpath(p) for p in sys.argv[3].splitlines() if p}

    try:
        plans = json.load(sys.stdin)
    except ValueError:
        plans = None
    if not isinstance(plans, list):
        print("{}")
        return

    by_id, by_path = index_plans(plans)
    for path in sorted(plan_paths):
        child = by_path.get(path)
        if not child or child.get("status") != "complete":
            continue
        parent_id = stale_parent_id(child, by_id)
        if parent_id is None or not claim_marker(conv_id, child, parent_id, tmp_dir):
            continue
        print(nudge_decision(child.get("id") or os.path.basename(path), parent_id))
        return

    print("{}")


if __name__ == "__main__":
    main()
