#!/usr/bin/env python3
"""PreToolUse guard: deny gh writes to GitHub surfaces that a settings repository owns.

Reads the hook payload on stdin. GUARD_SETTINGS_REPO names that repository as owner/name;
GUARD_PROJECT overrides the payload cwd as the session project. A non-empty
GUARD_UNREADABLE_CONFIG names a config table that could not be read: no project is then exempt.
"""
import json
import os
import re
import shlex
import sys

OWNED_REPO_SUBPATHS = (
    "keys", "collaborators", "invitations", "rulesets", "topics", "pages",
    "vulnerability-alerts", "automated-security-fixes", "actions/permissions",
    "private-vulnerability-reporting", "code-scanning/default-setup",
    "subscription", "transfer",
)
OWNED_REPO_COMMANDS = {"create", "edit", "rename", "archive", "unarchive", "delete"}
SHORT_FLAGS_WITH_VALUE = {"X", "f", "F", "H", "q", "t", "p"}
FLAGS_WITH_VALUE = {
    "-X", "--method", "-f", "-F", "--field", "--raw-field", "-H", "--header",
    "--jq", "-q", "--input", "-t", "--template", "--hostname", "--cache",
    "-p", "--preview",
}
BODY_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
SEPARATORS = set(";&|()")
LEADING_WORDS = {"env", "command", "exec", "sudo", "nohup", "time", "then", "do", "else", "if", "!", "{"}
WRAPPER_FLAGS_WITH_VALUE = {
    "env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
    "sudo": {"-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from", "-D", "--chdir", "-T", "--command-timeout"},
}
GH_FLAGS_WITH_VALUE = {"-R", "--repo", "--hostname"}

REASON = (
    "{repo} owns this GitHub surface. Check there first whether the change can "
    "and should be made through that repo, and name the change for the operator "
    "instead of applying it from this project."
)
UNREADABLE_REASON = (
    "Cannot read {table}, which names the repository that owns this GitHub surface. "
    "Name the problem for the operator; the command can run once the file is fixed."
)


def endpoint_is_owned(endpoint):
    path = endpoint.lstrip("/").split("?", 1)[0]
    if path == "user/repos":
        return True
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != "repos":
        return False
    rest = "/".join(parts[3:])
    if rest == "":
        return True
    if re.match(r"^branches/[^/]+/protection(/|$)", rest):
        return True
    return any(rest == p or rest.startswith(p + "/") for p in OWNED_REPO_SUBPATHS)


def api_write_to_owned(args):
    method = None
    has_body = False
    endpoint = None
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, value = arg.partition("=")
        if len(arg) > 2 and arg[0] == "-" and arg[1] in SHORT_FLAGS_WITH_VALUE:
            name, value, eq = arg[:2], arg[2:].lstrip("="), "="
        if arg in FLAGS_WITH_VALUE or (eq and name in FLAGS_WITH_VALUE):
            if not eq:
                i += 1
                value = args[i] if i < len(args) else ""
            if name in ("-X", "--method"):
                method = value.upper()
            if name in BODY_FLAGS:
                has_body = True
        elif not arg.startswith("-") and endpoint is None:
            endpoint = arg
        i += 1
    if endpoint is None:
        return False
    writes = method in WRITE_METHODS or (method is None and has_body)
    return writes and endpoint_is_owned(endpoint)


def strip_gh_global_flags(tokens):
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in GH_FLAGS_WITH_VALUE else 1
    return ["gh"] + tokens[i:]


def strip_leading_wrappers(tokens):
    while tokens:
        head = tokens[0]
        if ENV_ASSIGNMENT.match(head):
            tokens = tokens[1:]
            continue
        if head not in LEADING_WORDS:
            break
        tokens = tokens[1:]
        flags_with_val = WRAPPER_FLAGS_WITH_VALUE.get(head, ())
        while tokens and tokens[0].startswith("-") and tokens[0] != "-":
            flag = tokens[0]
            if flag == "--":
                tokens = tokens[1:]
                break
            tokens = tokens[2:] if flag in flags_with_val else tokens[1:]
    return tokens


def segment_is_denied(tokens):
    tokens = strip_leading_wrappers(tokens)
    if not tokens or os.path.basename(tokens[0]) != "gh":
        return False
    tokens = strip_gh_global_flags(tokens)
    if len(tokens) < 3:
        return False
    if tokens[1] == "repo":
        if tokens[2] in OWNED_REPO_COMMANDS:
            return True
        return tokens[2] == "deploy-key" and len(tokens) > 3 and tokens[3] in ("add", "delete")
    if tokens[1] == "api":
        return api_write_to_owned(tokens[2:])
    return False


def split_segments(command):
    text = command.replace("\\\n", " ").replace("\n", " ; ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    segments, current = [], []
    for token in lexer:
        if set(token) <= SEPARATORS:
            segments.append(current)
            current = []
        else:
            current.append(token)
    segments.append(current)
    return segments


def command_is_denied(command):
    try:
        segments = split_segments(command)
    except ValueError:
        segments = [part.split() for part in re.split(r"[;&|()\n]", command)]
    return any(segment_is_denied(segment) for segment in segments)


def read_payload(stream):
    try:
        data = json.load(stream)
        command = data["tool_input"]["command"]
    except (ValueError, KeyError, TypeError):
        return None, None
    return data, command if isinstance(command, str) else None


def is_exempt_project(data, repo):
    project = os.environ.get("GUARD_PROJECT") or data.get("cwd") or ""
    return os.path.basename(project.rstrip("/")) == os.path.basename(repo)


def denial_reason(data):
    table = os.environ.get("GUARD_UNREADABLE_CONFIG")
    if table:
        return UNREADABLE_REASON.format(table=table)
    repo = os.environ["GUARD_SETTINGS_REPO"]
    return None if is_exempt_project(data, repo) else REASON.format(repo=repo)


def emit_denial(reason):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))


def main():
    data, command = read_payload(sys.stdin)
    if command is None or not command_is_denied(command):
        return
    reason = denial_reason(data)
    if reason:
        emit_denial(reason)


if __name__ == "__main__":
    main()
