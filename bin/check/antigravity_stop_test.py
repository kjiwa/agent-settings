#!/usr/bin/env python3
"""Tests for bin/antigravity_stop_fields.py and bin/antigravity_stop_nudge.py, the Python behind antigravity-stop-plan.sh."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent.parent
FIELDS = BIN_DIR / "antigravity_stop_fields.py"
NUDGE = BIN_DIR / "antigravity_stop_nudge.py"
SEP = "\x1f"


def run(script, stdin, *args):
    raw = stdin if isinstance(stdin, str) else json.dumps(stdin)
    done = subprocess.run([sys.executable, str(script), *args], input=raw, capture_output=True, text=True, check=False)
    return done.returncode, done.stdout


class StopFieldsTests(unittest.TestCase):
    def test_fields_are_joined_in_order(self):
        payload = {
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
            "conversationId": "c1",
            "artifactDirectoryPath": "/tmp/a",
        }
        self.assertEqual(run(FIELDS, payload), (0, SEP.join(["NO_TOOL_CALL", "true", "false", "c1", "/tmp/a"]) + "\n"))

    def test_missing_and_non_string_fields_are_empty(self):
        payload = {"terminationReason": 3, "fullyIdle": None, "conversationId": ["x"]}
        self.assertEqual(run(FIELDS, payload), (0, SEP * 4 + "\n"))

    def test_separators_and_newlines_in_values_become_spaces(self):
        payload = {"conversationId": f"a{SEP}b\r\nc"}
        self.assertEqual(run(FIELDS, payload), (0, SEP * 3 + "a b  c" + SEP + "\n"))

    def test_unparseable_or_non_object_payload_prints_nothing(self):
        for payload in ("", "not json", [], "5", "null"):
            self.assertEqual(run(FIELDS, payload), (0, ""), payload)


class StopNudgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.child = self.tmp / "child.md"
        self.parent = self.tmp / "parent.md"
        self.child.write_text("c", encoding="utf-8")
        self.parent.write_text("p", encoding="utf-8")
        self.plans = [
            {"id": "child", "path": str(self.child), "status": "complete", "parent": "parent", "started": "2026-01-02T00:00:00Z"},
            {"id": "parent", "path": str(self.parent)},
        ]

    def set_parent_mtime(self, iso_epoch):
        os.utime(self.parent, (iso_epoch, iso_epoch))

    def nudge(self, plans=None, conv="conv/1"):
        tmp_dir = self.tmp / "markers"
        tmp_dir.mkdir(exist_ok=True)
        return run(NUDGE, self.plans if plans is None else plans, conv, str(tmp_dir), str(self.child))

    def test_stale_parent_nudges_once_per_conversation_and_plan(self):
        self.set_parent_mtime(1767225600)  # 2026-01-01, before the child started
        rc, out = self.nudge()
        decision = json.loads(out)
        self.assertEqual(rc, 0)
        self.assertEqual(decision["decision"], "continue")
        self.assertIn("Child plan child is complete, but parent plan parent was not updated in this session.", decision["reason"])
        self.assertIn("parent plan's Progress", decision["reason"])
        self.assertEqual((self.tmp / "markers" / "agent-settings-stop-nudge-conv_1-child").read_text(encoding="utf-8"), "parent\n")
        self.assertEqual(self.nudge(), (0, "{}\n"))

    def test_updated_parent_does_not_nudge(self):
        self.set_parent_mtime(1767398400)  # 2026-01-03
        self.assertEqual(self.nudge(), (0, "{}\n"))

    def test_incomplete_child_or_missing_links_do_not_nudge(self):
        self.set_parent_mtime(1767225600)
        self.plans[0]["status"] = "partial"
        self.assertEqual(self.nudge(), (0, "{}\n"))
        self.plans[0]["status"] = "complete"
        for key, value in (("parent", ""), ("started", ""), ("parent", "unknown"), ("started", "not-a-date")):
            plans = [dict(self.plans[0], **{key: value}), self.plans[1]]
            self.assertEqual(self.nudge(plans), (0, "{}\n"), (key, value))

    def test_unreadable_plan_list_allows(self):
        for stdin in ("not json", '{"a": 1}', "[]"):
            self.assertEqual(run(NUDGE, stdin, "c", str(self.tmp), str(self.child)), (0, "{}\n"), stdin)


if __name__ == "__main__":
    unittest.main()
