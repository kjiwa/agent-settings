"""Pipe the report through the user's pager.

Width and bold are resolved against the real stdout before this module is
reached, so the pager receives what the terminal would have shown.
"""
import os
import shlex
import shutil
import signal
import subprocess
import sys

DEFAULT_PAGER = ["less"]
LESS_DEFAULT = "FRX"


def command():
    """The pager argv from PAGER, less if unset, None if empty or unparseable."""
    raw = os.environ.get("PAGER")
    if raw is None:
        return list(DEFAULT_PAGER)
    try:
        return shlex.split(raw) or None
    except ValueError:
        return None


def _is_less(argv):
    return os.path.basename(argv[0]) == "less"


def passes_bold():
    """True when the report is printed directly or paged by less, which shows bold with -R."""
    argv = command()
    return argv is None or _is_less(argv)


def _environment(argv):
    """LESS=FRX for less unless the operator set LESS: -R keeps bold, -F exits on one screen, -X leaves the text on screen."""
    env = dict(os.environ)
    if _is_less(argv):
        env.setdefault("LESS", LESS_DEFAULT)
    return env


def should_page(text, no_pager):
    return not no_pager and sys.stdout.isatty() and text.count("\n") + 1 > shutil.get_terminal_size().lines


def _start(argv):
    try:
        return subprocess.Popen(argv, stdin=subprocess.PIPE, env=_environment(argv), text=True, errors="replace")
    except OSError:
        return None


def show(text, no_pager=False):
    """Print text, through the pager when it is taller than the terminal."""
    argv = command() if should_page(text, no_pager) else None
    proc = _start(argv) if argv else None
    if proc is None:
        print(text)
        return
    _feed(proc, text)


def _feed(proc, text):
    """Write text and wait, leaving Ctrl-C to the pager as git does."""
    interrupt = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with proc.stdin:
            proc.stdin.write(text + "\n")
    except BrokenPipeError:
        pass
    finally:
        proc.wait()
        signal.signal(signal.SIGINT, interrupt)
