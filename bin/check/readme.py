#!/usr/bin/env python3
"""Validate that README.md is a complete, accurate map of the tracked files.

Usage: readme.py <repo-dir> [<readme-file>]

Every backticked repo path in the README must exist in git-tracked files or
their ancestor directories, and every tracked file must be covered by a
backticked token: its own path, an ancestor directory, its basename when no
other tracked file shares it, or (for skills) its skill directory name. Brace
groups such as `build/{CLAUDE,AGENTS}.md` expand before matching. A token is
only checked for existence when its first segment is a tracked top-level name,
and glob tokens are skipped, so a typo in the first segment is not caught.

A `.sh` or `.py` name inside a mermaid block must be a tracked path or the
basename of one. Names starting with `~`, `$` or `/` are not repo paths and
are not checked.
"""
import collections
import os
import re
import subprocess
import sys

EXEMPT = {"README.md", "package-lock.json", ".gitignore"}  # matched by basename


def _expand(token):
    match = re.search(r"\{([^{}]*)\}", token)
    if not match:
        return [token]
    head, tail = token[: match.start()], token[match.end() :]
    return [t for alt in match.group(1).split(",") for t in _expand(head + alt + tail)]


def _tokens(text):
    found = set()
    for raw in re.findall(r"`([^`\s]+)`", text):
        for token in _expand(raw):
            found.add(re.split(r"[:#]", token)[0].rstrip("/"))
    return found


def _diagram_scripts(text):
    fence = r"^[ \t]*```mermaid\n(.*?)^[ \t]*```"
    blocks = re.findall(fence, text, re.MULTILINE | re.DOTALL)
    names = (n for b in blocks for n in re.findall(r"[~$\w./-]+\.(?:sh|py)\b", b))
    return {n.removeprefix("./") for n in names if not n.startswith(("~", "$", "/"))}


def _ancestors(path):
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def _covered(path, tokens, basenames):
    if path in tokens:
        return True
    name = os.path.basename(path)
    if name in tokens and basenames[name] == 1:
        return True
    if any(a in tokens for a in _ancestors(path)):
        return True
    parts = path.split("/")
    return parts[0] == "skills" and len(parts) > 2 and parts[1] in tokens


def validate_readme(repo, readme_path):
    with open(readme_path, encoding="utf-8") as f:
        text = f.read()
    tokens = _tokens(text)
    tracked = subprocess.check_output(
        ["git", "-C", repo, "ls-files", "-z"], text=True, encoding="utf-8"
    ).split("\0")
    tracked = [p for p in tracked if p]
    tracked_set = set(tracked)
    tracked_dirs = {anc for p in tracked for anc in _ancestors(p)}
    tracked_paths = tracked_set | tracked_dirs
    basenames = collections.Counter(os.path.basename(p) for p in tracked)
    roots = {p.split("/")[0] for p in tracked}

    failures = []
    for token in sorted(tokens):
        if token.split("/")[0] not in roots or "*" in token:
            continue
        if token not in tracked_paths:
            failures.append(f"README names a path that does not exist: {token}")
    for name in sorted(_diagram_scripts(text)):
        if name not in tracked_set and name not in basenames:
            failures.append(f"README diagram names a script that does not exist: {name}")
    for path in tracked:
        if os.path.basename(path) not in EXEMPT and not _covered(path, tokens, basenames):
            failures.append(f"README does not mention tracked file: {path}")
    return failures


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(f"usage: {sys.argv[0]} <repo-dir> [<readme-file>]")
    repo = sys.argv[1]
    readme = sys.argv[2] if len(sys.argv) > 2 else os.path.join(repo, "README.md")
    failures = validate_readme(repo, readme)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
