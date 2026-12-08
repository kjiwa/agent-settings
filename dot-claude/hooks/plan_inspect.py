#!/usr/bin/env python3
"""Inspect a PostToolUse payload for a plan-file write.

Usage: plan_inspect.py <plans-dir>   (payload on stdin)

If tool_input.file_path is a .md plan file under <plans-dir>, prints "PATH\t<file_path>"
followed by "TICK\t<line>" for each newly ticked `## Progress` line lacking evidence.
"""
import json
import re
import sys

EVIDENCE = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b|#\d+|\x60[^\x60]+\x60|observed:")
TICK = re.compile(r"^\s*- \[[xX]\]")


def plan_target(data, plans_dir):
    tool_input = data.get("tool_input") if isinstance(data, dict) else None
    path = tool_input.get("file_path") if isinstance(tool_input, dict) else None
    if not isinstance(path, str) or not path.startswith(plans_dir + "/") or not path.endswith(".md"):
        return None, None
    return tool_input, path


def written_text(tool_input):
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        pairs = [
            (e.get("old_string"), e.get("new_string"))
            for e in edits
            if isinstance(e, dict) and isinstance(e.get("new_string"), str)
        ]
        return pairs, None
    pairs = []
    if isinstance(tool_input.get("new_string"), str):
        pairs.append((tool_input.get("old_string"), tool_input.get("new_string")))
    content = tool_input.get("content") if isinstance(tool_input.get("content"), str) else None
    return pairs, content


def line_was_ticked(line, edit_pairs, content):
    stripped = line.strip()
    if content is not None and stripped in content:
        return True
    for old_s, new_s in edit_pairs:
        if stripped in new_s and not (isinstance(old_s, str) and stripped in old_s):
            return True
        if (
            isinstance(old_s, str)
            and "[ ]" in old_s
            and ("[x]" in new_s or "[X]" in new_s)
            and new_s.strip() in line
        ):
            return True
    return False


def unevidenced_ticks(lines, edit_pairs, content):
    in_progress = False
    in_fence = False
    for line in lines:
        if line.startswith("\x60\x60\x60"):
            in_fence = not in_fence
        elif in_fence:
            continue
        elif re.match(r"#{1,6} ", line):
            in_progress = line.strip() == "## Progress"
        elif in_progress and TICK.match(line) and line_was_ticked(line, edit_pairs, content) and not EVIDENCE.search(line):
            yield line.strip()


def main():
    plans_dir = sys.argv[1].rstrip("/")
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    tool_input, path = plan_target(data, plans_dir)
    if path is None:
        return

    print(f"PATH\t{path}")

    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return

    edit_pairs, content = written_text(tool_input)
    for line in unevidenced_ticks(lines, edit_pairs, content):
        print(f"TICK\t{line}")


if __name__ == "__main__":
    main()
