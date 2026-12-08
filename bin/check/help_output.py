import ast
import os
import re
import subprocess
import sys

WIDTHS = (40, 80, 140)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def help_text(script, columns, **env):
    environ = {key: value for key, value in os.environ.items() if key != "NO_COLOR"}
    result = subprocess.run(
        [sys.executable, str(script), "--help"],
        env=dict(environ, COLUMNS=str(columns), PYTHONDONTWRITEBYTECODE="1", **env),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def assert_help_reflows(test, script, options, terms, split=None):
    """`split` marks where the docstring divides into the description and the epilog printed after the options."""
    doc = ast.get_docstring(ast.parse(script.read_text(encoding="utf-8")))
    for columns in WIDTHS:
        with test.subTest(columns=columns):
            text = help_text(script, columns)
            lines = text.splitlines()
            test.assertEqual([ln for ln in lines if len(ln) > columns], [])
            squeezed = "".join(text.split())
            for part in doc.partition(split) if split else (doc,):
                test.assertIn("".join(part.split()), squeezed)
            for option in options:
                test.assertIn(option, text)
            first_words = {ln.split()[0] for ln in lines if ln.split()}
            test.assertEqual(set(terms) - first_words, set())


def assert_usage_fits_in_color(test, script):
    """A usage line that fits must not be stacked because its color codes were counted."""
    text = ANSI.sub("", help_text(script, 100, FORCE_COLOR="1"))
    test.assertIn("[-h]", text.splitlines()[0])
