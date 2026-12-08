#!/usr/bin/env python3
"""Save a model pick the way the VS Code extension does and assert it is put back.

Usage: model_pick.py <pick|edit> <claude-bin> <home> <base-url> <api-key> <baseline-settings.json> <capture-file>

Runs one stream-json Claude Code session against the mock API with a `model` saved in
<home>/.claude/settings.json that differs from the baseline's.

pick: the model is saved before the session starts, so no ConfigChange follows it, then
apply_flag_settings switches the session (PostModelSwitch). Once the saved model is the
baseline again, a turn must still go to the picked model.

edit: the file is rewritten while the session runs and nothing else is sent (ConfigChange).

Exits 0 when the saved `model` equals the baseline again, 1 otherwise.
"""
import collections
import json
import os
import queue
import subprocess
import sys
import threading
import time

RESPONSE_TIMEOUT = 30
RESTORE_TIMEOUT = 20
# A write that lands before the session watches the file raises no ConfigChange.
EDIT_RETRY_INTERVAL = 5
POLL_INTERVAL = 0.2
PROMPT = "model-pick-turn"

Case = collections.namedtuple("Case", "settings baseline pick capture")


def _read_lines(stream, lines):
    for line in stream:
        try:
            lines.put(json.loads(line))
        except ValueError:
            pass


def _send(proc, message):
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def _await_message(lines, wanted):
    deadline = time.monotonic() + RESPONSE_TIMEOUT
    while time.monotonic() < deadline:
        try:
            message = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        if wanted(message):
            return message
    return None


def _control(proc, lines, request_id, request):
    """Sends a control request; returns whether the session answered it with success."""
    _send(proc, {"type": "control_request", "request_id": request_id, "request": request})
    answer = _await_message(
        lines,
        lambda m: m.get("type") == "control_response" and m.get("response", {}).get("request_id") == request_id,
    )
    return answer is not None and answer["response"].get("subtype") == "success"


def _read_model(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("model")
    except (OSError, ValueError):
        return None


def _write_model(path, model):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data["model"] = model
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _await_model(path, model, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _read_model(path) == model:
            return True
        time.sleep(POLL_INTERVAL)
    return False


def _turn_models(capture, offset):
    """Models of the requests captured after byte `offset` that carry PROMPT."""
    models = []
    with open(capture, encoding="utf-8") as f:
        f.seek(offset)
        for line in f:
            body = json.loads(line).get("body")
            if isinstance(body, dict) and PROMPT in json.dumps(body.get("messages")):
                models.append(body.get("model"))
    return models


def _start(claude_bin, home, base_url, api_key):
    env = dict(os.environ, HOME=home, ANTHROPIC_API_KEY=api_key, ANTHROPIC_BASE_URL=base_url)
    return subprocess.Popen(
        [
            claude_bin, "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--permission-mode", "plan",
        ],
        cwd=home,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )


def _stop(proc):
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _initialize(proc):
    lines = queue.Queue()
    threading.Thread(target=_read_lines, args=(proc.stdout, lines), daemon=True).start()
    if not _control(proc, lines, "init", {"subtype": "initialize"}):
        return None
    return lines


def _run_pick(proc, lines, case):
    if not _control(proc, lines, "pick", {"subtype": "apply_flag_settings", "settings": {"model": case.pick}}):
        return "claude did not apply the picked model"
    if not _await_model(case.settings, case.baseline, RESTORE_TIMEOUT):
        return f"saved model is still {_read_model(case.settings)!r}, expected {case.baseline!r}"
    offset = os.path.getsize(case.capture)
    _send(
        proc,
        {"type": "user", "message": {"role": "user", "content": PROMPT}, "parent_tool_use_id": None, "session_id": ""},
    )
    if _await_message(lines, lambda m: m.get("type") == "result") is None:
        return "no result for the turn after the pick"
    models = _turn_models(case.capture, offset)
    if not any(case.pick in (model or "") for model in models):
        return f"the turn after the pick went to {models!r}, expected {case.pick!r}"
    return None


def _run_edit(case):
    deadline = time.monotonic() + RESTORE_TIMEOUT
    while time.monotonic() < deadline:
        _write_model(case.settings, case.pick)
        if _await_model(case.settings, case.baseline, EDIT_RETRY_INTERVAL):
            return None
    return f"saved model is still {_read_model(case.settings)!r}, expected {case.baseline!r}"


def main():
    mode, claude_bin, home, base_url, api_key, baseline_path, capture = sys.argv[1:8]
    with open(baseline_path, encoding="utf-8") as f:
        baseline = json.load(f)["model"]
    pick = "haiku" if baseline == "sonnet" else "sonnet"
    case = Case(os.path.join(home, ".claude", "settings.json"), baseline, pick, capture)
    if mode == "pick":
        _write_model(case.settings, case.pick)
    proc = _start(claude_bin, home, base_url, api_key)
    try:
        lines = _initialize(proc)
        if lines is None:
            failure = "no initialize response from claude"
        elif mode == "pick":
            failure = _run_pick(proc, lines, case)
        else:
            failure = _run_edit(case)
    finally:
        _stop(proc)
    if failure:
        print(f"model_pick {mode}: {failure}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
