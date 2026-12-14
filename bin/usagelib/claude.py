"""The Claude source: transcripts, the weekly reset, and the quota log."""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from . import ledger, scancache, transcript
from .warn import warn_once, warn_unreadable

CLAUDE_JSON = Path.home() / ".claude.json"
PROJECTS_DIR = Path.home() / ".claude" / "projects"
QUOTA_LOG = Path.home() / ".claude" / "quota-log.jsonl"
SCAN_CACHE = Path.home() / ".claude" / "usage-report-cache.db"


def load_current_reset():
    with open(CLAUDE_JSON, encoding="utf-8") as f:
        resets_at = json.load(f)["cachedUsageUtilization"]["utilization"]["seven_day"]["resets_at"]
    return ledger.parse_time(resets_at)


def roll_forward(reset, now):
    """A stale cached reset is advanced to the first one after now."""
    return reset + ledger.WEEK * max(0, (now - reset) // ledger.WEEK + 1)


@dataclass
class _Merged:
    session_starts: list = field(default_factory=list)
    turns_by_key: dict = field(default_factory=dict)
    lockouts_by_window: dict = field(default_factory=dict)
    cap_lockouts: list = field(default_factory=list)
    sessions: dict = field(default_factory=dict)


def _merge_sessions(record, is_top, session_id, merged):
    fields = {}
    if record["cwd"]:
        fields["cwd"] = record["cwd"]
    if "title" in record:
        fields["title"] = record["title"]
    if record["first_plan"] and is_top:
        fields["first_plan"] = {**record["first_plan"], "time": ledger.parse_time(record["first_plan"]["time"])}
    if record["start"] is not None and is_top:
        fields["start"] = ledger.parse_time(record["start"])
        merged.session_starts.append(fields["start"])
    if fields:
        merged.sessions.setdefault(session_id, {}).update(fields)


def _merge_turns(record, is_top, session_id, merged):
    for raw in record["turns"]:
        key = tuple(raw["key"]) if isinstance(raw["key"], list) else raw["key"]
        turn = {
            "time": ledger.parse_time(raw["time"]),
            "session_id": session_id,
            "is_subagent": not is_top,
            "model": raw["model"],
            "usage": raw["usage"],
        }
        ledger.keep_largest(merged.turns_by_key, key, turn)


def _merge_lockouts(record, merged):
    for lockout in record["lockouts"]:
        when = ledger.parse_time(lockout["time"])
        window = (lockout["limit_type"], lockout.get("resets_at", when))
        first, _ = merged.lockouts_by_window.get(window, (when, lockout["kind"]))
        merged.lockouts_by_window[window] = (min(when, first), lockout["kind"])
    merged.cap_lockouts.extend(ledger.parse_time(when) for when in record["cap_lockouts"])


def _merge_record(record, path, projects_dir, merged):
    is_top = path.parent.parent == projects_dir
    session_id = path.stem if is_top else path.parent.parent.name
    for message in record["warnings"]:
        warn_once(message)
    _merge_sessions(record, is_top, session_id, merged)
    _merge_turns(record, is_top, session_id, merged)
    _merge_lockouts(record, merged)


def _load_record(path, cache, changed):
    """The transcript's record, from the cache when its size and mtime match; None when unreadable."""
    try:
        stat = path.stat()
        cached = cache.get(str(path))
        if cached and cached[:2] == (stat.st_size, stat.st_mtime_ns):
            return cached[2]
        record = transcript.extract_file(path)
    except OSError as e:
        warn_unreadable(path, e)
        return None
    changed[str(path)] = (stat.st_size, stat.st_mtime_ns, record)
    return record


def _code_fingerprint():
    return scancache.fingerprint(transcript.__file__, ledger.__file__)


def _save_cache(cache_path, cache, changed, live_paths):
    if changed or cache.keys() - live_paths:
        scancache.store(cache_path, _code_fingerprint(), changed, live_paths)


def scan_transcripts(projects_dir, cache_path=None):
    """Return (session start times, turns, lockouts, sessions, spend-cap lockout times)."""
    paths = sorted(projects_dir.glob("*/**/*.jsonl"))
    cache = {}
    if cache_path:
        cache = scancache.load(cache_path, _code_fingerprint())
    changed = {}
    merged = _Merged()
    for path in paths:
        record = _load_record(path, cache, changed)
        if record is not None:
            _merge_record(record, path, projects_dir, merged)
    if cache_path:
        _save_cache(cache_path, cache, changed, {str(path) for path in paths})
    lockouts = list(merged.lockouts_by_window.values())
    return merged.session_starts, list(merged.turns_by_key.values()), lockouts, merged.sessions, merged.cap_lockouts


def _spend_reading(entry):
    """Return (dollars or None, enabled) from one quota-log line."""
    spend = entry.get("spend") or {}
    used = spend.get("used") or {}
    amount = used.get("amount_minor")
    dollars = None if amount is None else amount / 10 ** used.get("exponent", 2)
    return dollars, spend.get("enabled")


def load_quota_and_spend_readings(path):
    """Return (quota_readings, spend_readings) from one pass over quota-log.jsonl."""
    quota = {}
    spend = {}
    if path.is_file():
        for entry in transcript.read_jsonl(path):
            if not isinstance(entry, dict) or "fetchedAtMs" not in entry:
                continue
            ts = entry["fetchedAtMs"]
            if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
                warn_once("a quota-log record has no usable fetchedAtMs; it is skipped")
                continue
            try:
                reading = _spend_reading(entry)
                utilization = (entry.get("seven_day") or {}).get("utilization")
            except (AttributeError, TypeError, ValueError, OverflowError):
                warn_once("a quota-log record has an unusable spend amount, exponent, or seven_day; it is skipped")
                continue
            if utilization is not None:
                quota[ts] = utilization
            if reading != (None, None):
                spend[ts] = reading
    return sorted(quota.items()), [(ts, *reading) for ts, reading in sorted(spend.items())]


def load_activity():
    session_starts, turns, lockouts, sessions, cap_lockouts = scan_transcripts(PROJECTS_DIR, SCAN_CACHE)
    quota_readings, spend_readings = load_quota_and_spend_readings(QUOTA_LOG)
    first_plans = [s["first_plan"] for s in sessions.values() if "first_plan" in s]
    return ledger.Activity(
        session_starts, turns, lockouts, sessions, quota_readings, spend_readings, cap_lockouts, first_plans
    )


SOURCE = ledger.Source(
    title="Claude",
    pentimento_source="claude",
    ledger_columns=(
        "week",
        "sess",
        "plans",
        "out_M",
        "read_M",
        "locks",
        "quota%",
        "p/10%",
        "hit%",
        "prem%",
        "usd",
        "usd/%",
        "extra",
    ),
    outcome_rows=(
        ("p/10%", False, "{:.2f}"),
        ("usd/%", False, "{:.3f}"),
        ("plan1%", True, "{:.1f}"),
        ("usd/plan", False, "{:.2f}"),
        ("turns/plan", False, "{:.1f}"),
        ("ctx_k/turn", False, "{:.1f}"),
        ("hit%", True, "{:.1f}"),
    ),
    costliest_columns=("start", "project", "turns", "cold", "in_M", "prem%", "usd", "wk%"),
    levers={
        "re-reads": "fewer turns, /clear between tasks",
        "cold idle": "resume within the cache TTL",
        "cold bust": "compaction, /model switches, mid-session config edits",
        "subagents": "narrower subagent prompts",
    },
    loader=load_activity,
)
