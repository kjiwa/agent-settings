#!/usr/bin/env python3
"""Assert substrings against the requests captured by mock_api.py.

Usage: assert_prompt.py <capture-file> <prompt> <check> [check...]

Required checks run against the captured request whose body contains <prompt>,
the turn prompt the harness sent. Every string value in that body (system,
messages, tools) is searched: Claude Code's SessionStart hook output and
slash-command bodies land in `messages`, and Cline's registered skill names land
in the `skills` tool's description. Prints every failed check before exiting
non-zero, so one run shows all misses.

Prefix a check with `!` to assert it is absent from every captured request (the
hook's non-warning path: no broken-symlink text should appear).
"""
import json
import sys


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)


def _flatten(body):
    return "\n".join(_strings(body))


def _load_haystacks(capture_path):
    try:
        with open(capture_path, encoding="utf-8") as f:
            lines = [line for line in f if line.strip()]
    except FileNotFoundError:
        sys.exit(f"{capture_path}: no requests captured")
    if not lines:
        sys.exit(f"{capture_path}: no requests captured")
    haystacks = []
    for idx, line in enumerate(lines, start=1):
        try:
            record = json.loads(line)
            body = record["body"]
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            sys.exit(f"{capture_path}:{idx}: malformed capture line: {exc}")
        haystacks.append(_flatten(body))
    return haystacks


def _parse_args(argv):
    if len(argv) < 4:
        sys.exit(f"usage: {argv[0]} <capture-file> <prompt> <check> [check...]")
    capture_path, prompt, checks = argv[1], argv[2], argv[3:]
    if not prompt:
        sys.exit("empty prompt")
    for check in checks:
        if check in ("", "!"):
            sys.exit(f"empty check string: {check!r}")
    return capture_path, prompt, checks


def _select_turn(haystacks, prompt, capture_path):
    turn = [h for h in haystacks if prompt in h]
    if not turn:
        sys.exit(f"{capture_path}: no captured request contains prompt {prompt!r}")
    return turn[-1]


def _failed_checks(checks, haystacks, turn_haystack):
    failures = []
    for check in checks:
        if check.startswith("!"):
            if any(check[1:] in h for h in haystacks):
                failures.append(f"unexpected: {check[1:]}")
        elif check not in turn_haystack:
            failures.append(f"missing: {check}")
    return failures


def main():
    capture_path, prompt, checks = _parse_args(sys.argv)
    haystacks = _load_haystacks(capture_path)
    failures = _failed_checks(checks, haystacks, _select_turn(haystacks, prompt, capture_path))
    if failures:
        for failure in failures:
            print(failure, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
