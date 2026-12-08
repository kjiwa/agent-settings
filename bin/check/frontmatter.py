#!/usr/bin/env python3
"""Validate the YAML frontmatter of an agent, command, or skill markdown file.

Usage: frontmatter.py <file.md> <agent|command|skill>
"""
import os
import sys

import yaml
from schema import ALLOWED_EFFORTS

ALLOWED_KEYS = {
    "agent": {"name", "description", "model", "effort", "tools", "disallowedTools", "omitClaudeMd"},
    "command": {"description", "argument-hint", "allowed-tools", "model", "disable-model-invocation", "effort"},
    "skill": {
        "name", "description", "when_to_use", "argument-hint", "arguments",
        "disable-model-invocation", "user-invocable", "allowed-tools",
        "disallowed-tools", "model", "effort", "context", "agent", "background",
        "hooks", "paths", "shell", "metadata", "license", "compatibility",
    },
}
REQUIRED_KEYS = {
    "agent": {"name", "description"},
    "command": {"description"},
    "skill": {"name", "description"},
}


def extract_frontmatter(path):
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"{path}: missing opening --- frontmatter delimiter")
    frontmatter = []
    for line in lines[1:]:
        if line.strip() == "---":
            return "".join(frontmatter)
        frontmatter.append(line)
    raise ValueError(f"{path}: missing closing --- frontmatter delimiter")


def check_agent_can_use_skill(path, data):
    if "tools" in data and "Skill" not in data["tools"]:
        raise ValueError(f"{path}: 'tools' must list Skill")
    if "Skill" in data.get("disallowedTools", []):
        raise ValueError(f"{path}: 'disallowedTools' must not list Skill")


def load_frontmatter(path):
    raw = extract_frontmatter(path)
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML frontmatter: {exc}") from exc
    if not isinstance(data, dict):
        raise TypeError(f"{path}: frontmatter is not a YAML mapping")
    return data


def check_key(path, key, val, kind):
    if key not in ALLOWED_KEYS[kind]:
        raise ValueError(f"{path}: unverified frontmatter key '{key}'")
    if key == "effort" and str(val).lower() not in ALLOWED_EFFORTS:
        raise ValueError(f"{path}: invalid effort level '{val}'")
    if key in ("tools", "disallowedTools") and not isinstance(val, list):
        raise ValueError(f"{path}: '{key}' must be a list")
    if key == "disable-model-invocation" and not isinstance(val, bool):
        raise ValueError(f"{path}: '{key}' must be a boolean")
    if key in REQUIRED_KEYS[kind] and (val is None or (isinstance(val, str) and not val.strip())):
        raise ValueError(f"{path}: required frontmatter key '{key}' is empty")


def check_required_keys(path, data, kind):
    missing = REQUIRED_KEYS[kind] - set(data.keys())
    if missing:
        raise ValueError(f"{path}: missing required frontmatter key(s): {', '.join(sorted(missing))}")


def check_skill_name_matches_directory(path, data):
    if "name" not in data:
        return
    name = str(data["name"])
    dir_name = os.path.basename(os.path.dirname(os.path.abspath(path)))
    if name != dir_name:
        raise ValueError(f"{path}: name '{name}' does not match directory '{dir_name}'")


def validate_file(path, kind):
    if kind not in ALLOWED_KEYS:
        raise ValueError(f"unknown frontmatter kind '{kind}' (expected agent, command, or skill)")
    data = load_frontmatter(path)
    for key, val in data.items():
        check_key(path, key, val, kind)
    check_required_keys(path, data, kind)
    if kind == "agent":
        check_agent_can_use_skill(path, data)
    if kind == "skill":
        check_skill_name_matches_directory(path, data)


def main():
    if len(sys.argv) != 3:
        sys.exit(f"usage: {sys.argv[0]} <file.md> <agent|command|skill>")
    try:
        validate_file(sys.argv[1], sys.argv[2])
    except (OSError, TypeError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
