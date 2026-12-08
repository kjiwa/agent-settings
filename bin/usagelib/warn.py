"""Warnings on stderr."""
import sys

WARNED = set()


def warn(message):
    print(f"usage-report.py: {message}", file=sys.stderr)


def warn_once(message):
    if message not in WARNED:
        WARNED.add(message)
        warn(message)


def warn_unreadable(path, error):
    warn(f"cannot read {path}: {error}; it is skipped")
