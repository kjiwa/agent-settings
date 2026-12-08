#!/usr/bin/env python3
"""Tests for bin/harness/seed_claude_json.py, which seeds the harness test's .claude.json."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "harness" / "seed_claude_json.py"


class SeedClaudeJsonTests(unittest.TestCase):
    def test_writes_onboarding_key_approval_and_trusted_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / ".claude.json"
            subprocess.run([sys.executable, str(SCRIPT), str(target), "/fake/home", "abc123"], check=True)
            self.assertEqual(
                json.loads(target.read_text(encoding="utf-8")),
                {
                    "hasCompletedOnboarding": True,
                    "customApiKeyResponses": {"approved": ["abc123"], "rejected": []},
                    "projects": {"/fake/home": {"hasTrustDialogAccepted": True}},
                },
            )

    def test_unwritable_target_fails(self):
        done = subprocess.run([sys.executable, str(SCRIPT), "/nonexistent-dir/x.json", "/h", "k"], capture_output=True, check=False)
        self.assertNotEqual(done.returncode, 0)


if __name__ == "__main__":
    unittest.main()
