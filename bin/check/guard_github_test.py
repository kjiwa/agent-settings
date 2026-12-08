#!/usr/bin/env python3
"""Tests for dot-claude/hooks/guard_github.py: the GitHub write guard behind guard-github.sh."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HOOKS_DIR = ROOT / "dot-claude" / "hooks"
SCRIPT = HOOKS_DIR / "guard_github.py"
SETTINGS_REPO = "example/github-settings"
sys.path.insert(0, str(HOOKS_DIR))

import guard_github


def run_guard(command, cwd="/work/other", project=None, raw=None, unreadable=""):
    payload = raw if raw is not None else json.dumps({"cwd": cwd, "tool_input": {"command": command}})
    env = {k: v for k, v in os.environ.items() if k != "GUARD_PROJECT"}
    env["GUARD_SETTINGS_REPO"] = "" if unreadable else SETTINGS_REPO
    env["GUARD_UNREADABLE_CONFIG"] = unreadable
    if project is not None:
        env["GUARD_PROJECT"] = project
    done = subprocess.run([sys.executable, str(SCRIPT)], input=payload, capture_output=True, text=True, env=env, check=False)
    return done.returncode, done.stdout


class GuardDecisionTests(unittest.TestCase):
    def assertDenied(self, command, **kwargs):
        rc, out = run_guard(command, **kwargs)
        self.assertEqual(rc, 0, command)
        decision = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(decision["hookEventName"], "PreToolUse")
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn(f"{SETTINGS_REPO} owns this GitHub surface", decision["permissionDecisionReason"])

    def assertAllowed(self, command, **kwargs):
        rc, out = run_guard(command, **kwargs)
        self.assertEqual((rc, out), (0, ""), command)

    def test_repo_commands_are_denied(self):
        for command in (
            "gh repo create foo",
            "gh repo edit o/r --description x",
            "gh repo rename new-name",
            "gh repo archive o/r",
            "gh repo unarchive o/r",
            "gh repo delete o/r --yes",
            "gh repo deploy-key add key.pub",
            "gh repo deploy-key delete 12",
        ):
            self.assertDenied(command)

    def test_repo_reads_are_allowed(self):
        for command in ("gh repo view o/r", "gh repo list", "gh repo deploy-key list", "gh repo clone o/r", "gh repo", "gh"):
            self.assertAllowed(command)

    def test_api_writes_to_owned_endpoints_are_denied(self):
        for command in (
            "gh api -X PUT repos/o/r/collaborators/u",
            "gh api --method DELETE repos/o/r",
            "gh api --method=patch repos/o/r",
            "gh api -XPOST repos/o/r/topics",
            "gh api -X=PUT repos/o/r/pages",
            "gh api repos/o/r/rulesets -f name=x",
            "gh api repos/o/r/rulesets --input body.json",
            "gh api -X PUT /repos/o/r/branches/main/protection",
            "gh api -X DELETE repos/o/r/branches/main/protection/required_status_checks",
            "gh api -X PUT repos/o/r/actions/permissions/workflow",
            "gh api -X POST repos/o/r/transfer",
            "gh api -X POST user/repos -f name=x",
            "gh api -X PUT 'repos/o/r/subscription?x=1'",
            "gh api -H 'Accept: x' -X PUT repos/o/r/keys",
        ):
            self.assertDenied(command)

    def test_api_reads_and_unowned_endpoints_are_allowed(self):
        for command in (
            "gh api repos/o/r",
            "gh api -X GET repos/o/r/rulesets",
            "gh api repos/o/r/issues -f title=x",
            "gh api -X POST repos/o/r/issues",
            "gh api -X PUT repos/o/r/branches/main",
            "gh api -X POST repos/o/r/pulls/1/comments",
            "gh api -X DELETE user/keys/1",
            "gh api -X PUT repos/o",
            "gh api",
            "gh api -X PUT",
            "gh pr create --title x",
        ):
            self.assertAllowed(command)

    def test_wrappers_and_global_flags_are_stripped(self):
        for command in (
            "FOO=1 BAR=2 gh repo delete o/r",
            "env -u HOME gh repo delete o/r",
            "env -- gh repo delete o/r",
            "sudo -u root gh repo delete o/r",
            "sudo -g wheel -D /tmp nohup time gh repo delete o/r",
            "command gh repo delete o/r",
            "exec gh repo delete o/r",
            "/usr/local/bin/gh repo delete o/r",
            "gh -R o/r repo delete",
            "gh --hostname example.com api -X PUT repos/o/r/topics",
            "if gh repo delete o/r; then true; fi",
            "! gh repo delete o/r",
        ):
            self.assertDenied(command)

    def test_other_commands_are_allowed(self):
        for command in ("echo gh repo delete o/r", "git push", "ls | grep gh", "ghx repo delete o/r", "cat gh"):
            self.assertAllowed(command)

    def test_compound_commands_are_split(self):
        for command in (
            "echo hi && gh repo archive o/r",
            "true || gh repo archive o/r",
            "echo a; gh repo archive o/r",
            "echo a | gh repo archive o/r",
            "(gh repo archive o/r)",
            "echo a\ngh repo archive o/r",
            "echo a \\\n&& gh repo archive o/r",
            "sleep 1 & gh repo archive o/r",
        ):
            self.assertDenied(command)
        self.assertAllowed("echo a &")

    def test_unbalanced_quote_falls_back_to_plain_split(self):
        self.assertDenied('echo "unterminated; gh repo delete x')
        self.assertAllowed('echo "unterminated; gh repo view x')

    def test_settings_repository_project_is_exempt(self):
        self.assertAllowed("gh repo delete o/r", cwd="/work/github-settings")
        self.assertAllowed("gh repo delete o/r", cwd="/work/github-settings/")
        self.assertAllowed("gh repo delete o/r", cwd="/work/other", project="/work/github-settings")
        self.assertDenied("gh repo delete o/r", cwd="/work/other-github-settings")
        self.assertDenied("gh repo delete o/r", cwd="/work/github-settings/sub")

    def test_guard_project_overrides_cwd(self):
        self.assertDenied("gh repo delete o/r", cwd="/work/github-settings", project="/work/other")

    def test_empty_guard_project_falls_back_to_cwd(self):
        self.assertAllowed("gh repo delete o/r", cwd="/work/github-settings", project="")

    def test_missing_cwd_is_not_exempt(self):
        rc, out = run_guard(None, raw=json.dumps({"tool_input": {"command": "gh repo delete o/r"}}))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_malformed_payloads_are_allowed(self):
        for raw in (
            "",
            "not json",
            "[]",
            "null",
            "{}",
            '{"tool_input": null}',
            '{"tool_input": {}}',
            '{"tool_input": {"command": 5}}',
            '{"tool_input": {"command": ["gh", "repo", "delete"]}}',
        ):
            self.assertEqual(run_guard(None, raw=raw), (0, ""), raw)


class UnreadableConfigTests(unittest.TestCase):
    TABLE = "/home/user/.config/agent-settings/config"

    def test_guarded_writes_are_denied_in_any_project(self):
        for command, cwd in (
            ("gh repo delete o/r", "/work/other"),
            ("gh api -X PUT repos/o/r/topics", "/work/github-settings"),
        ):
            rc, out = run_guard(command, cwd=cwd, unreadable=self.TABLE)
            self.assertEqual(rc, 0, command)
            decision = json.loads(out)["hookSpecificOutput"]
            self.assertEqual(decision["permissionDecision"], "deny")
            self.assertIn(self.TABLE, decision["permissionDecisionReason"])

    def test_other_commands_are_allowed(self):
        for command in ("gh pr view 1", "gh repo view o/r", "ls"):
            self.assertEqual(run_guard(command, cwd="/work/github", unreadable=self.TABLE), (0, ""), command)


class GuardSeamTests(unittest.TestCase):
    def test_endpoint_ownership(self):
        owned = ("user/repos", "/repos/o/r", "repos/o/r/keys/1", "repos/o/r/branches/main/protection", "repos/o/r/actions/permissions")
        unowned = ("repos/o", "repos/o/r/issues", "repos/o/r/branches/main", "orgs/o/repos", "repos/o/r/keysx")
        self.assertTrue(all(guard_github.endpoint_is_owned(e) for e in owned))
        self.assertFalse(any(guard_github.endpoint_is_owned(e) for e in unowned))

    def test_strip_leading_wrappers(self):
        strip = guard_github.strip_leading_wrappers
        self.assertEqual(strip(["A=1", "env", "-u", "X", "gh", "repo"]), ["gh", "repo"])
        self.assertEqual(strip(["sudo", "-u", "root", "--", "gh"]), ["gh"])
        self.assertEqual(strip(["echo", "gh"]), ["echo", "gh"])

    def test_split_segments_breaks_on_separators_and_newlines(self):
        self.assertEqual(guard_github.split_segments("a b && c | d\ne"), [["a", "b"], ["c"], ["d"], ["e"]])
        self.assertEqual(guard_github.split_segments("echo 'a;b'"), [["echo", "a;b"]])


if __name__ == "__main__":
    unittest.main()
