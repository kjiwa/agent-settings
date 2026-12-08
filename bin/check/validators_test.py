#!/usr/bin/env python3
"""Unit tests for bin/check/{frontmatter,settings,readme}.py and bin/harness/assert_prompt.py."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

CHECK_DIR = os.path.dirname(os.path.abspath(__file__))
HARNESS_DIR = os.path.join(os.path.dirname(CHECK_DIR), "harness")
sys.path.insert(0, CHECK_DIR)
sys.path.insert(0, HARNESS_DIR)

import assert_prompt
import readme
import settings

try:
    import frontmatter
except ModuleNotFoundError:
    frontmatter = None


class FrontmatterTests(unittest.TestCase):
    @unittest.skipIf(frontmatter is None, "PyYAML not installed")
    def test_unknown_kind_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("---\ndescription: ok\n---\n")
            with self.assertRaises(ValueError):
                frontmatter.validate_file(path, "bogus")

    @unittest.skipIf(frontmatter is None, "PyYAML not installed")
    def test_empty_required_key_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cmd.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("---\ndescription:\n---\n")
            with self.assertRaises(ValueError):
                frontmatter.validate_file(path, "command")

    @unittest.skipIf(frontmatter is None, "PyYAML not installed")
    def test_invalid_yaml_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cmd.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("---\ndescription: [unclosed\n---\n")
            with self.assertRaises(ValueError):
                frontmatter.validate_file(path, "command")

    @unittest.skipIf(frontmatter is None, "PyYAML not installed")
    def test_agent_can_use_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.md")
            for blocked in ("tools: [Bash, Read]", "disallowedTools: [Skill]"):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"---\nname: a\ndescription: ok\n{blocked}\n---\n")
                with self.assertRaises(ValueError, msg=blocked):
                    frontmatter.validate_file(path, "agent")
            for allowed in ("tools: [Bash, Read, Skill]", "disallowedTools: [Write]"):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"---\nname: a\ndescription: ok\n{allowed}\n---\n")
                frontmatter.validate_file(path, "agent")

    @unittest.skipIf(frontmatter is None, "PyYAML not installed")
    def test_skill_name_uses_abspath(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = os.path.join(tmp, "my-skill")
            os.mkdir(skill_dir)
            path = os.path.join(skill_dir, "SKILL.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write("---\nname: my-skill\ndescription: ok\n---\n")
            old_cwd = os.getcwd()
            try:
                os.chdir(skill_dir)
                frontmatter.validate_file("SKILL.md", "skill")
            finally:
                os.chdir(old_cwd)


class SettingsTests(unittest.TestCase):
    def test_sandbox_null_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"sandbox": None, "permissions": {"deny": []}}, f)
            settings.validate_settings(path)

    def test_credential_allow_mode_does_not_satisfy_deny(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            data = {
                "permissions": {"deny": ["Read(~/.aws/**)"]},
                "sandbox": {"credentials": {"files": [{"path": "~/.aws/**", "mode": "allow"}]}},
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            with self.assertRaises(ValueError):
                settings.validate_settings(path)

    def test_invalid_effort_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"effortLevel": "turbo"}, f)
            with self.assertRaises(ValueError):
                settings.validate_settings(path)


class ReadmeTests(unittest.TestCase):
    def test_untracked_file_not_accepted_as_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "-C", tmp, "init", "-q"], check=True)
            os.makedirs(os.path.join(tmp, "docs"))
            tracked = os.path.join(tmp, "docs", "A.md")
            untracked = os.path.join(tmp, "docs", "UNTRACKED.md")
            for p in (tracked, untracked):
                with open(p, "w", encoding="utf-8") as f:
                    f.write("x\n")
            subprocess.run(["git", "-C", tmp, "add", "docs/A.md"], check=True)
            readme_path = os.path.join(tmp, "README.md")
            with open(readme_path, "w", encoding="utf-8") as f:
                f.write("`docs/A.md` and `docs/UNTRACKED.md`\n")
            failures = readme.validate_readme(tmp, readme_path)
            self.assertEqual(failures, ["README names a path that does not exist: docs/UNTRACKED.md"])

    def test_missing_script_in_diagram_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "-C", tmp, "init", "-q"], check=True)
            os.makedirs(os.path.join(tmp, "bin"))
            with open(os.path.join(tmp, "bin", "a.sh"), "w", encoding="utf-8") as f:
                f.write("x\n")
            subprocess.run(["git", "-C", tmp, "add", "bin/a.sh"], check=True)
            readme_path = os.path.join(tmp, "README.md")
            with open(readme_path, "w", encoding="utf-8") as f:
                f.write(
                    "`bin/`\n\n```mermaid\nflowchart LR\n"
                    '  a["a.sh<br/>bin/a.sh"] -->|"gone.sh"| b["~/.x/own.sh bin/no.py"]\n```\n'
                    "- item\n\n  ```mermaid\n  ./bin/a.sh $DIR/x.sh <dir>/y.sh deep.py\n  ```\n"
                )
            self.assertEqual(
                readme.validate_readme(tmp, readme_path),
                [
                    "README diagram names a script that does not exist: bin/no.py",
                    "README diagram names a script that does not exist: deep.py",
                    "README diagram names a script that does not exist: gone.sh",
                ],
            )


class AssertPromptTests(unittest.TestCase):
    def test_malformed_capture_line_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = os.path.join(tmp, "cap.jsonl")
            with open(cap, "w", encoding="utf-8") as f:
                f.write("{not-json\n")
            with self.assertRaises(SystemExit) as ctx:
                assert_prompt._load_haystacks(cap)
            self.assertIn("malformed capture line", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
