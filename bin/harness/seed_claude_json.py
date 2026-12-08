#!/usr/bin/env python3
"""Seed a .claude.json that skips onboarding, approves the fake API key and trusts the home directory.

Usage: seed_claude_json.py <claude-json-path> <cwd> <key-last-20>
"""
import json
import sys


def main():
    path, cwd, last20 = sys.argv[1], sys.argv[2], sys.argv[3]
    data = {
        "hasCompletedOnboarding": True,
        "customApiKeyResponses": {"approved": [last20], "rejected": []},
        "projects": {cwd: {"hasTrustDialogAccepted": True}},
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


if __name__ == "__main__":
    main()
