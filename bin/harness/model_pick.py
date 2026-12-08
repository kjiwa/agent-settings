#!/usr/bin/env python3
"""Save a model pick the way the VS Code extension does and assert it is put back.

Usage: model_pick.py <pick|edit> <claude-bin> <home> <base-url> <api-key> <baseline-settings.json>

Starts one stream-json Claude Code session against the mock API, then rewrites
<home>/.claude/settings.json atomically with a `model` that differs from the
baseline's. `pick` also sends apply_flag_settings to the session (PostModelSwitch);
`edit` writes the file only (ConfigChange). Exits 0 once the saved `model` equals
the baseline again, 1 after a timeout.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time

INIT_TIMEOUT = 20
RESTORE_TIMEOUT = 20
POLL_INTERVAL = 0.2


def _read_lines(stream, lines):
    for line in stream:
        try:
            lines.put(json.loads(line))
        except ValueError:
            pass


def _send(proc, message):
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def _await_response(lines, request_id):
    deadline = time.monotonic() + INIT_TIMEOUT
    while time.monotonic() < deadline:
        try:
            message = lines.get(timeout=0.5)
        except queue.Empty:
            continue
        if (
            message.get("type") == "control_response"
            and message.get("response", {}).get("request_id") == request_id
        ):
            return True
    return False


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


def _await_model(path, model):
    deadline = time.monotonic() + RESTORE_TIMEOUT
    while time.monotonic() < deadline:
        if _read_model(path) == model:
            return True
        time.sleep(POLL_INTERVAL)
    return False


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


def _run(mode, proc, settings, baseline):
    lines = queue.Queue()
    threading.Thread(target=_read_lines, args=(proc.stdout, lines), daemon=True).start()
    _send(proc, {"type": "control_request", "request_id": "init", "request": {"subtype": "initialize"}})
    if not _await_response(lines, "init"):
        print(f"model_pick {mode}: no initialize response from claude", file=sys.stderr)
        return 1
    pick = "haiku" if baseline == "sonnet" else "sonnet"
    _write_model(settings, pick)
    if mode == "pick":
        _send(
            proc,
            {
                "type": "control_request",
                "request_id": "pick",
                "request": {"subtype": "apply_flag_settings", "settings": {"model": pick}},
            },
        )
    if not _await_model(settings, baseline):
        print(
            f"model_pick {mode}: saved model is still {_read_model(settings)!r}, expected {baseline!r}",
            file=sys.stderr,
        )
        return 1
    return 0


def main():
    mode, claude_bin, home, base_url, api_key, baseline_path = sys.argv[1:7]
    with open(baseline_path, encoding="utf-8") as f:
        baseline = json.load(f)["model"]
    settings = os.path.join(home, ".claude", "settings.json")
    proc = _start(claude_bin, home, base_url, api_key)
    try:
        status = _run(mode, proc, settings, baseline)
    finally:
        _stop(proc)
    sys.exit(status)


if __name__ == "__main__":
    main()
