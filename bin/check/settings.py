#!/usr/bin/env python3
"""Validate a settings JSON file: effort levels, hook commands, credential deny lists.

Usage: settings.py <settings.json>
"""
import json
import os
import re
import subprocess
import sys

from schema import ALLOWED_EFFORTS

HOOK_REF_RE = re.compile(r"\$HOME/\.claude/hooks/([^\"\s]+)")


def _check_effort(path, label, value):
    if value is not None and str(value).lower() not in ALLOWED_EFFORTS:
        raise ValueError(f"{path}: invalid {label} '{value}'")


def validate_efforts(path, data):
    _check_effort(path, "effortLevel", data.get("effortLevel"))
    model_settings = data.get("modelSettings")
    if not isinstance(model_settings, dict):
        return
    for model_name, mcfg in model_settings.items():
        if not isinstance(mcfg, dict):
            continue
        for key in ("effortLevel", "maxEffortLevel"):
            _check_effort(path, f"{key} for model '{model_name}'", mcfg.get(key))


def _iter_command_hooks(hooks):
    if not isinstance(hooks, dict):
        return
    for event, matchers in hooks.items():
        if not isinstance(matchers, list):
            continue
        for matcher in matchers:
            hook_list = (matcher.get("hooks") or []) if isinstance(matcher, dict) else []
            if not isinstance(hook_list, list):
                continue
            for hook in hook_list:
                if isinstance(hook, dict) and hook.get("type") == "command":
                    yield event, hook


def validate_hooks(path, data):
    hooks_dir = os.path.join(os.path.dirname(os.path.abspath(path)), "hooks")
    for event, hook in _iter_command_hooks(data.get("hooks")):
        cmd = hook.get("command")
        if not cmd or not isinstance(cmd, str) or not cmd.strip():
            raise ValueError(f"{path}: empty hook command in {event}")
        res = subprocess.run(["sh", "-n"], input=cmd, text=True, check=False)
        if res.returncode != 0:
            raise ValueError(f"{path}: syntax error in hook command: {cmd}")
        for name in HOOK_REF_RE.findall(cmd):
            hook_file = os.path.join(hooks_dir, name)
            if not (os.path.isfile(hook_file) and os.access(hook_file, os.X_OK)):
                raise ValueError(f"{path}: hook command references missing or non-executable {hook_file}")


def _strip_glob(path_str):
    return path_str.removesuffix("/**")


def validate_credential_parity(path, data):
    permissions = data.get("permissions")
    sandbox = data.get("sandbox")
    credentials = sandbox.get("credentials") if isinstance(sandbox, dict) else None
    if not (isinstance(permissions, dict) and isinstance(credentials, dict)):
        return
    denied = {
        _strip_glob(entry[len("Read("):-1])
        for entry in (permissions.get("deny") or [])
        if isinstance(entry, str) and entry.startswith("Read(") and entry.endswith(")")
    }
    listed = {
        _strip_glob(entry["path"])
        for entry in (credentials.get("files") or [])
        if isinstance(entry, dict) and entry.get("mode") == "deny" and isinstance(entry.get("path"), str)
    }
    if denied != listed:
        raise ValueError(
            f"{path}: permissions.deny Read paths and sandbox.credentials.files differ: "
            f"only in deny {sorted(denied - listed)}, only in credentials {sorted(listed - denied)}"
        )


def validate_settings(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise TypeError(f"{path}: settings root must be a JSON object")
    validate_efforts(path, data)
    validate_hooks(path, data)
    validate_credential_parity(path, data)


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <settings.json>")
    try:
        validate_settings(sys.argv[1])
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
