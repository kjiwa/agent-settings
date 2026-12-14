"""One transcript's facts as a JSON-serializable record."""
import json
from dataclasses import dataclass, field

from . import ledger

FIVE_HOUR_LIMIT = "five_hour"
WEEKLY_LIMIT_PREFIX = "seven_day"  # also per-model limits, such as seven_day_opus
PLAN_TOOL = "ExitPlanMode"


def read_jsonl(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _lockout_text(message):
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            return block.get("text") or ""
    return ""


def _rate_limit_info(entry):
    return entry.get("quotaLimits") or (entry.get("apiErrorParams") or {}).get("rate_limit_info") or {}


def is_spend_cap(entry, text):
    """True when a rate_limit error says a spend cap blocked extra usage."""
    reason = _rate_limit_info(entry).get("overageDisabledReason")
    return reason == "out_of_credits" or "spend limit" in text


def _lockout_kind(limit_type):
    """Return '5h', 'wk', or None for an unrecognized rateLimitType."""
    if limit_type == FIVE_HOUR_LIMIT:
        return "5h"
    if str(limit_type).startswith(WEEKLY_LIMIT_PREFIX):
        return "wk"
    return None


def _extract_usage(message):
    usage_raw = message.get("usage") or {}
    cache_creation = usage_raw.get("cache_creation") or {}
    return {
        "input_tokens": usage_raw.get("input_tokens") or 0,
        "ephemeral_5m_input_tokens": cache_creation.get("ephemeral_5m_input_tokens") or 0,
        "ephemeral_1h_input_tokens": cache_creation.get("ephemeral_1h_input_tokens") or 0,
        "cache_read_input_tokens": usage_raw.get("cache_read_input_tokens") or 0,
        "output_tokens": usage_raw.get("output_tokens") or 0,
    }


def _unpriced_features(usage):
    features = []
    if usage.get("speed") not in (None, "standard"):
        features.append(f"speed {usage['speed']!r}")
    if usage.get("inference_geo") == "us":
        features.append("inference_geo 'us'")
    if (usage.get("server_tool_use") or {}).get("web_search_requests"):
        features.append("web searches")
    return features


@dataclass
class _FileScan:
    turns_by_key: dict = field(default_factory=dict)
    lockouts_by_window: dict = field(default_factory=dict)
    cap_lockouts: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    session: dict = field(default_factory=dict)
    first_plan: dict | None = None
    plan_is_error: bool | None = None

    def warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)


def _entry_time(entry, scan):
    """The entry's timestamp, or None when it has none or cannot be read."""
    ts = entry.get("timestamp")
    if ts is None:
        return None
    try:
        return ledger.parse_time(ts)
    except (TypeError, ValueError, OverflowError):
        scan.warn("a record has an unreadable timestamp; it is skipped")
        return None


def _record_lockout(entry, when, scan):
    """Keep the earliest time of each limit window, so parallel agents count once."""
    info = _rate_limit_info(entry)
    limit_type = info.get("rateLimitType")
    kind = _lockout_kind(limit_type)
    if not kind:
        if limit_type:
            scan.warn(f"rate limit type {limit_type!r} is not counted in locks")
        return
    lockout = scan.lockouts_by_window.setdefault(
        (limit_type, info.get("resetsAt", when)), {"limit_type": limit_type, "kind": kind, "time": when}
    )
    if "resetsAt" in info:
        lockout["resets_at"] = info["resetsAt"]
    lockout["time"] = min(when, lockout["time"])


def _scan_response(entry, fallback_key, when, scan):
    message = entry.get("message") or {}
    if entry.get("error") == "rate_limit":
        _record_lockout(entry, when, scan)
        if is_spend_cap(entry, _lockout_text(message)):
            scan.cap_lockouts.append(when)
        return
    model = message.get("model")
    if model == "<synthetic>":
        return
    for feature in _unpriced_features(message.get("usage") or {}):
        scan.warn(f"usage has {feature}; its surcharge is not priced")
    key = message.get("id") or entry.get("uuid") or fallback_key
    ledger.keep_largest(scan.turns_by_key, key, {"time": when, "model": model, "usage": _extract_usage(message)})


def _note_session_fields(entry, session):
    if entry.get("cwd"):
        session.setdefault("cwd", entry["cwd"])
    if entry.get("type") == "ai-title":
        session["title"] = entry.get("aiTitle")


def _blocks(entry):
    content = (entry.get("message") or {}).get("content")
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _note_plan_call(entry, when, scan):
    """Remember the session's first ExitPlanMode call."""
    if scan.first_plan is not None:
        return
    for block in _blocks(entry):
        model = entry["message"].get("model")
        if block.get("type") == "tool_use" and block.get("name") == PLAN_TOOL and isinstance(model, str):
            scan.first_plan = {"id": block.get("id"), "time": when, "model": model}
            return


def _note_plan_result(entry, scan):
    """Remember whether the first plan's result is an error (revised or declined)."""
    for block in _blocks(entry):
        if block.get("type") == "tool_result" and scan.first_plan and block.get("tool_use_id") == scan.first_plan["id"]:
            scan.plan_is_error = bool(block.get("is_error"))


def _first_plan(scan):
    """The first plan with its verdict, None when there is no plan or no result."""
    if scan.first_plan is None or scan.plan_is_error is None:
        return None
    return {"time": scan.first_plan["time"].isoformat(), "model": scan.first_plan["model"], "approved": not scan.plan_is_error}


def _record(scan, start):
    return {
        "start": start and start.isoformat(),
        "cwd": scan.session.get("cwd"),
        **({"title": scan.session["title"]} if "title" in scan.session else {}),
        "first_plan": _first_plan(scan),
        "turns": [
            {"key": key, "time": turn["time"].isoformat(), "model": turn["model"], "usage": turn["usage"]}
            for key, turn in scan.turns_by_key.items()
        ],
        "lockouts": [{**lockout, "time": lockout["time"].isoformat()} for lockout in scan.lockouts_by_window.values()],
        "cap_lockouts": [when.isoformat() for when in scan.cap_lockouts],
        "warnings": scan.warnings,
    }


def extract_file(path):
    """Read a transcript into a record; an unreadable file raises OSError and yields nothing."""
    scan = _FileScan()
    start = None
    for index, entry in enumerate(read_jsonl(path)):
        if not isinstance(entry, dict):
            continue
        when = _entry_time(entry, scan)
        start = start or when
        _note_session_fields(entry, scan.session)
        if entry.get("type") == "assistant" and when is not None:
            _scan_response(entry, (str(path), index), when, scan)
            if not entry.get("isSidechain"):
                _note_plan_call(entry, when, scan)
        elif entry.get("type") == "user" and not entry.get("isSidechain"):
            _note_plan_result(entry, scan)
    return _record(scan, start)
