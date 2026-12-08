#!/usr/bin/env python3
"""Print the Antigravity Stop payload fields antigravity-stop-plan.sh needs, joined by 0x1f."""
import json
import sys


def clean(val):
    if isinstance(val, bool):
        return "true" if val else "false"
    if not isinstance(val, str):
        return ""
    return val.replace("\x1f", " ").replace("\r", " ").replace("\n", " ")


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict):
        return

    fields = [
        clean(data.get("terminationReason")),
        clean(data.get("fullyIdle")),
        clean(data.get("continuationActive")),
        clean(data.get("conversationId")),
        clean(data.get("artifactDirectoryPath")),
    ]
    print("\x1f".join(fields))


if __name__ == "__main__":
    main()
