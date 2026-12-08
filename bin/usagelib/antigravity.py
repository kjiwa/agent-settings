"""The Antigravity source: the conversation databases under ~/.gemini."""
import contextlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import ledger, protobuf
from .warn import warn, warn_once, warn_unreadable

GEMINI_DIR = Path.home() / ".gemini"
# That `-n` and `-tiered` bill as the base model is unverified.
MODEL_SUFFIXES = ("-medium", "-high", "-low", "-thinking", "-n", "-tiered")
UNREADABLE = (sqlite3.Error, OSError, OverflowError, TypeError, ValueError)


def base_model_id(model):
    """Drop effort and serving suffixes, leaving the id the price list names."""
    while suffix := next((s for s in MODEL_SUFFIXES if model.endswith(s)), None):
        model = model.removesuffix(suffix)
    return model


def _query(path, *statements):
    """Return each statement's rows. A database with no -wal file opens as immutable,
    because a read-only open of a WAL database would have to create one."""
    mode = "mode=ro" if path.with_name(path.name + "-wal").exists() else "immutable=1"
    uri = f"{path.absolute().as_uri()}?{mode}"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        return [db.execute(statement).fetchall() for statement in statements]


def _step_times(steps):
    """Return {step index: time} for the steps that carry one."""
    times = {}
    for index, metadata in steps:
        seconds = protobuf.lookup(metadata, 1, 1)
        if seconds is not None:
            times[index] = datetime.fromtimestamp(seconds, UTC)
    return times


def _usage(counts):
    def tokens(number):
        return counts.get(number, [0])[0]

    return {
        "input_tokens": tokens(2),
        "ephemeral_5m_input_tokens": tokens(4),
        "ephemeral_1h_input_tokens": 0,
        "cache_read_input_tokens": tokens(5),
        "output_tokens": tokens(3),
    }


def _decode_generation(data, step_times):
    """Return (response id, turn) for a generation, or None if it used no tokens.
    The turn's time is its first timed step's, or None if no step has one."""
    generation = protobuf.lookup(data, 1)
    counts = protobuf.parse(protobuf.lookup(generation, 4) or b"")
    usage = _usage(counts)
    if not any(usage.values()):
        return None
    steps = protobuf.unpack_varints(protobuf.lookup(data, 2) or b"")
    model = str(protobuf.lookup(generation, 19) or b"unknown", "utf-8")
    turn = {
        "time": next((step_times[i] for i in steps if i in step_times), None),
        "model": base_model_id(model),
        "usage": usage,
    }
    return str(counts.get(11, [b""])[0], "utf-8"), turn


def _read_conversation(path):
    """Return (start time or None, [(response key, turn)]) from one database."""
    steps, generations = _query(
        path,
        "select idx, metadata from steps order by idx",
        "select idx, data from gen_metadata order by idx",
    )
    step_times = _step_times(steps)
    responses = []
    for index, data in generations:
        if decoded := _decode_generation(data, step_times):
            response_id, turn = decoded
            responses.append((response_id or (path.stem, index), turn))
    return next(iter(step_times.values()), None), responses


def _drop_untimed(path, responses):
    """Omit the turns no week can hold, saying how many."""
    timed = [(key, turn) for key, turn in responses if turn["time"] is not None]
    if untimed := len(responses) - len(timed):
        noun = "generation" if untimed == 1 else "generations"
        warn(f"{path} has {untimed} {noun} without a step time; omitted")
    return timed


def _workspace_path(workspace_uris):
    try:
        uris = json.loads(workspace_uris or "[]")
    except ValueError:
        uris = workspace_uris
    if not uris:
        return None
    if not (isinstance(uris, list) and isinstance(uris[0], str)):
        warn_once("a conversation summary has an unreadable workspace_uris; its cwd is omitted")
        return None
    return unquote(urlsplit(uris[0]).path)


def _load_summaries(roots):
    """Return {conversation id: its title, cwd and parent, where set}."""
    summaries = {}
    for path in (root / "conversation_summaries.db" for root in roots):
        if not path.is_file():
            continue
        try:
            [rows] = _query(
                path,
                "select conversation_id, title, workspace_uris, parent_conversation_id"
                " from conversation_summaries",
            )
            for conversation_id, title, workspace_uris, parent in rows:
                found = {"title": title, "cwd": _workspace_path(workspace_uris), "parent": parent}
                summary = summaries.setdefault(conversation_id, {})
                summary.update({key: value for key, value in found.items() if value})
        except UNREADABLE as e:
            warn_unreadable(path, e)
    return summaries


def _root_conversation(conversation_id, summaries):
    """The top-level conversation that started this one, itself if it has no parent."""
    seen = set()
    while conversation_id not in seen:
        seen.add(conversation_id)
        parent = summaries.get(conversation_id, {}).get("parent")
        if not parent:
            break
        conversation_id = parent
    return conversation_id


def scan_conversations(gemini_dir):
    """Return (session start times, turns, sessions) across the Antigravity data
    directories, counting each response once and subagents under their parent."""
    roots = sorted(gemini_dir.glob("antigravity*"))
    sessions = _load_summaries(roots)
    turns_by_response = {}
    starts = {}
    for path in sorted(p for root in roots for p in root.glob("conversations/*.db")):
        try:
            start, responses = _read_conversation(path)
        except UNREADABLE as e:
            warn_unreadable(path, e)
            continue
        session_id = _root_conversation(path.stem, sessions)
        is_subagent = session_id != path.stem
        for key, turn in _drop_untimed(path, responses):
            owned = dict(turn, session_id=session_id, is_subagent=is_subagent)
            ledger.keep_largest(turns_by_response, key, owned)
        if start is not None and not is_subagent:
            starts[session_id] = min(start, starts.get(session_id, start))
    for session_id, start in starts.items():
        sessions.setdefault(session_id, {})["start"] = start
    return list(starts.values()), list(turns_by_response.values()), sessions


def load_activity():
    session_starts, turns, sessions = scan_conversations(GEMINI_DIR)
    return ledger.Activity(session_starts, turns, [], sessions, [], [], [])


SOURCE = ledger.Source(
    title="Antigravity",
    pentimento_source="antigravity",
    ledger_columns=("week", "sess", "plans", "out_M", "read_M", "hit%", "usd"),
    outcome_rows=(
        ("usd/plan", False, "{:.2f}"),
        ("turns/plan", False, "{:.1f}"),
        ("ctx_k/turn", False, "{:.1f}"),
        ("hit%", True, "{:.1f}"),
    ),
    costliest_columns=("start", "project", "turns", "cold", "in_M", "usd", "wk%"),
    levers={
        "re-reads": "fewer turns, a new conversation between tasks",
        "cold idle": "resume within the cache TTL",
        "cold bust": "compaction, model switches, mid-session config edits",
        "subagents": "narrower subagent prompts",
    },
    loader=load_activity,
)
