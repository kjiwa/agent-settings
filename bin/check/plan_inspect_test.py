#!/usr/bin/env python3
"""Tests for dot-claude/hooks/plan_inspect.py: the plan-file inspection behind check-plan.sh."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "dot-claude" / "hooks" / "plan_inspect.py"

PLAN = """# Plan

## Progress
- [x] bare step
- [x] cited a1b2c3d4
- [x] cited #12
- [x] cited `cmd`
- [x] observed: it passed
- [ ] open step

## Notes
- [x] outside progress

```
## Progress
- [x] fenced
```
"""


def inspect(payload, plans_dir):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    done = subprocess.run([sys.executable, str(SCRIPT), str(plans_dir)], input=raw, capture_output=True, text=True, check=False)
    return done.returncode, done.stdout.splitlines()


class PlanInspectTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.plans = Path(self._tmp.name) / "plans"
        self.plans.mkdir()
        self.plan = self.plans / "a.md"
        self.plan.write_text(PLAN, encoding="utf-8")

    def test_write_reports_every_ticked_line_without_evidence(self):
        rc, lines = inspect({"tool_input": {"file_path": str(self.plan), "content": PLAN}}, self.plans)
        self.assertEqual(rc, 0)
        self.assertEqual(lines, [f"PATH\t{self.plan}", "TICK\t- [x] bare step"])

    def test_edit_reports_only_the_newly_ticked_line(self):
        payload = {"tool_input": {"file_path": str(self.plan), "old_string": "- [ ] bare step", "new_string": "- [x] bare step"}}
        self.assertEqual(inspect(payload, self.plans)[1], [f"PATH\t{self.plan}", "TICK\t- [x] bare step"])

    def test_edit_that_leaves_ticked_line_unchanged_reports_nothing(self):
        payload = {"tool_input": {"file_path": str(self.plan), "old_string": "- [x] bare step\n", "new_string": "- [x] bare step\n- [x] cited #1\n"}}
        self.assertEqual(inspect(payload, self.plans)[1], [f"PATH\t{self.plan}"])

    def test_multi_edit_checks_each_edit(self):
        edits = [{"old_string": "- [ ] bare step", "new_string": "- [x] bare step"}, {"old_string": "x", "new_string": "y"}]
        payload = {"tool_input": {"file_path": str(self.plan), "edits": edits}}
        self.assertEqual(inspect(payload, self.plans)[1], [f"PATH\t{self.plan}", "TICK\t- [x] bare step"])

    def test_trailing_slash_on_plans_dir_is_ignored(self):
        payload = {"tool_input": {"file_path": str(self.plan), "content": "x"}}
        self.assertEqual(inspect(payload, f"{self.plans}/")[1][0], f"PATH\t{self.plan}")

    def test_missing_plan_file_reports_only_the_path(self):
        missing = self.plans / "gone.md"
        payload = {"tool_input": {"file_path": str(missing), "content": "- [x] bare step"}}
        self.assertEqual(inspect(payload, self.plans), (0, [f"PATH\t{missing}"]))

    def test_other_payloads_print_nothing(self):
        outside = Path(self._tmp.name) / "b.md"
        outside.write_text(PLAN, encoding="utf-8")
        text = self.plans / "a.txt"
        text.write_text(PLAN, encoding="utf-8")
        for payload in (
            "not json",
            "",
            [],
            {},
            {"tool_input": None},
            {"tool_input": {"file_path": 5}},
            {"tool_input": {"file_path": str(outside), "content": PLAN}},
            {"tool_input": {"file_path": str(text), "content": PLAN}},
            {"tool_input": {"file_path": f"{self.plans}-sibling/a.md", "content": PLAN}},
        ):
            self.assertEqual(inspect(payload, self.plans), (0, []), payload)


if __name__ == "__main__":
    unittest.main()
