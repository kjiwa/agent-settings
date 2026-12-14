"""Weekly ledger rows, their metrics, and the data shapes a source provides."""
import json
import statistics
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import pricing

WEEK = timedelta(days=7)
BASELINE_WEEKS = 4
CHANGE_FLAG = 0.25  # relative move that flags a non-share metric
SHARE_FLAG_POINTS = 10.0  # point move that flags a share metric
MIN_FLAG_TURNS = 20  # a week with fewer turns is never flagged
MIN_FLAG_PLANS = 10  # nor is plan1% in a week with fewer first plans
MODEL_KEY = "model:"
SHARED_OUTCOME_ROWS = (
    ("usd/plan", False, "{:.2f}"),
    ("turns/plan", False, "{:.1f}"),
    ("ctx_k/turn", False, "{:.1f}"),
    ("hit%", True, "{:.1f}"),
)
SHARED_LEVERS = {"cold idle": "resume within the cache TTL", "subagents": "narrower subagent prompts"}


@dataclass(frozen=True)
class Activity:
    session_starts: list
    turns: list
    lockouts: list
    sessions: dict
    quota_readings: list
    spend_readings: list  # (fetchedAtMs, dollars or None, enabled)
    cap_lockouts: list  # times a spend cap blocked extra usage
    first_plans: list = ()  # {"time", "model", "approved"} per session's first presented plan


@dataclass(frozen=True)
class Source:
    title: str
    pentimento_source: str
    ledger_columns: tuple
    outcome_rows: tuple  # (metric key, is_share, format)
    costliest_columns: tuple
    levers: dict  # change-table row key -> what moves it
    loader: Callable[[], Activity]


def parse_time(value):
    if not isinstance(value, str):
        raise TypeError(f"not a timestamp: {value!r}")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def load_plan_times():
    """Return {pentimento source: plan start times} from one pentimento call."""
    result = subprocess.run(
        ["pentimento", "list", "--status", "complete", "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
    )
    times = {}
    for plan in json.loads(result.stdout):
        times.setdefault(plan["source"], []).append(parse_time(plan.get("started") or plan["created"]))
    return times


def keep_largest(turns_by_key, key, turn):
    """Keep the turn with the most output tokens per key, the first of equals, at the
    key's earliest time."""
    previous = turns_by_key.get(key)
    if previous is None:
        turns_by_key[key] = turn
        return
    larger = turn["usage"]["output_tokens"] > previous["usage"]["output_tokens"]
    turns_by_key[key] = dict(turn if larger else previous, time=min(turn["time"], previous["time"]))


def next_monday(moment):
    """The first Monday 00:00 UTC after moment."""
    midnight = moment.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(days=7 - midnight.weekday())


def compute_gaps(turns):
    """Set turn['gap'] to the time since the previous top-level turn in its session."""
    by_session = {}
    for turn in turns:
        if not turn["is_subagent"]:
            by_session.setdefault(turn["session_id"], []).append(turn)
    for session_turns in by_session.values():
        session_turns.sort(key=lambda t: t["time"])
        previous_time = None
        for turn in session_turns:
            turn["gap"] = None if previous_time is None else turn["time"] - previous_time
            previous_time = turn["time"]


def baseline_median(values):
    """Median of up to the BASELINE_WEEKS most recent values, ignoring missing weeks."""
    present = [v for v in list(values)[-BASELINE_WEEKS:] if v is not None]
    return statistics.median(present) if present else None


def flagged(value, baseline, is_share):
    """True when value has moved from baseline by more than the change-flag rule."""
    if value is None or baseline is None:
        return False
    if is_share:
        return abs(value - baseline) > SHARE_FLAG_POINTS
    if baseline == 0:
        return value != 0
    return abs(value - baseline) / abs(baseline) > CHANGE_FLAG


def quota_segments_total(utilizations):
    """Sum each segment's peak, where a segment ends at any drop in utilization."""
    total = 0
    peak = None
    previous = None
    for value in utilizations:
        if previous is not None and value < previous:
            total += peak
            peak = None
        peak = value if peak is None else max(peak, value)
        previous = value
    return total + (peak or 0)


def _is_enabled_spend(dollars, enabled):
    return dollars is not None and enabled is not False


def spend_accruals(readings):
    """Return (fetchedAtMs, dollars) per enabled reading: its rise over the previous
    enabled one, or the whole reading when there is none or spend dropped (a monthly
    reset). The first reading is only a baseline."""
    accruals = []
    before = None
    for index, (fetched_ms, after, enabled) in enumerate(readings):
        if not _is_enabled_spend(after, enabled):
            continue
        if index > 0:
            rose = before is not None and after >= before
            accruals.append((fetched_ms, after - before if rose else after))
        before = after
    return accruals


def week_of(moment, first_boundary):
    """Return the week index of moment relative to first_boundary, floored."""
    return (moment - first_boundary) // WEEK


def _new_row(plans):
    return {
        "extra": None,
        "extra_is_lower_bound": False,
        "last_spend_reading": None,
        "sessions": 0,
        "plans": plans,
        "out": 0,
        "cache": 0,
        "lockouts": {"5h": 0, "wk": 0},
        "util": [],
        "usd": 0.0,
        "usd_premium": 0.0,
        "usd_subagent": 0.0,
        "total_input": 0,
        "turn_count": 0,
        "unpriced_turns": 0,
        "parts": pricing.new_cost_parts(),
        "model_usd": {},
        "first_plans": {},
    }


def _accumulate_turn(row, turn):
    usage = turn["usage"]
    row["out"] += usage["output_tokens"]
    row["cache"] += usage["cache_read_input_tokens"]
    row["total_input"] += pricing.total_input_tokens(usage)
    row["turn_count"] += 1
    parts = pricing.cost_parts(turn, turn.get("gap"))
    if parts is None:
        row["unpriced_turns"] += 1
        return
    cost = sum(parts.values())
    row["usd"] += cost
    if pricing.is_premium(turn["model"]):
        row["usd_premium"] += cost
    row["model_usd"][turn["model"]] = row["model_usd"].get(turn["model"], 0.0) + cost
    if turn["is_subagent"]:
        row["usd_subagent"] += cost
    else:
        for part, value in parts.items():
            row["parts"][part] += value


def _from_ms(fetched_ms):
    return datetime.fromtimestamp(fetched_ms / 1000, UTC)


def _accumulate_spend(bucket, spend, cap_lockouts):
    """Total each week's extra spend, marking it a lower bound when a spend cap hit
    after the week's last enabled reading."""
    for fetched_ms, dollars in spend_accruals(spend):
        if (row := bucket(_from_ms(fetched_ms))) is not None:
            row["extra"] = (row["extra"] or 0.0) + dollars
    for fetched_ms, dollars, enabled in spend:
        moment = _from_ms(fetched_ms)
        if _is_enabled_spend(dollars, enabled) and (row := bucket(moment)) is not None:
            row["last_spend_reading"] = moment
    for moment in cap_lockouts:
        if (row := bucket(moment)) is not None:
            last = row["last_spend_reading"]
            if last is None or moment > last:
                row["extra_is_lower_bound"] = True


def _add_sessions(bucket, session_starts):
    for moment in session_starts:
        if (row := bucket(moment)) is not None:
            row["sessions"] += 1


def _add_plans(bucket, plan_times):
    for moment in plan_times or []:
        if (row := bucket(moment)) is not None:
            row["plans"] += 1


def _add_turns(bucket, turns):
    for turn in turns:
        if (row := bucket(turn["time"])) is not None:
            _accumulate_turn(row, turn)


def _add_first_plans(bucket, first_plans):
    for plan in first_plans:
        if (row := bucket(plan["time"])) is not None:
            counts = row["first_plans"].setdefault(plan["model"], [0, 0])
            counts[0] += plan["approved"]
            counts[1] += 1


def _add_lockouts(bucket, lockouts):
    for moment, kind in lockouts:
        if (row := bucket(moment)) is not None:
            row["lockouts"][kind] += 1


def _add_utilization(bucket, readings):
    for fetched_ms, utilization in readings:
        if (row := bucket(_from_ms(fetched_ms))) is not None:
            row["util"].append(utilization)


def build_rows(first_boundary, count, activity, plan_times):
    compute_gaps(activity.turns)
    rows = [_new_row(None if plan_times is None else 0) for _ in range(count)]

    def bucket(moment):
        index = week_of(moment, first_boundary)
        return rows[index] if 0 <= index < count else None

    _add_sessions(bucket, activity.session_starts)
    _add_plans(bucket, plan_times)
    _add_turns(bucket, activity.turns)
    _add_first_plans(bucket, activity.first_plans)
    _add_lockouts(bucket, activity.lockouts)
    _add_utilization(bucket, activity.quota_readings)
    _accumulate_spend(bucket, activity.spend_readings, activity.cap_lockouts)
    return rows


def build_weeks(activity, plan_times, current_reset):
    """Return (first week's start, rows) from the earliest data through the window
    ending at current_reset."""
    turn_times = [t["time"] for t in activity.turns]
    earliest = min(activity.session_starts + (plan_times or []) + turn_times + [current_reset - WEEK])
    count = -((earliest - current_reset) // WEEK)
    first_boundary = current_reset - count * WEEK
    rows = build_rows(first_boundary, count, activity, plan_times)
    return first_boundary, rows


def derive_metrics(row, models=()):
    """The row's derived values, with a share for each of models, used or not."""
    quota = quota_segments_total(row["util"]) if row["util"] else None
    usd = row["usd"]
    plans = row["plans"]
    turns = row["turn_count"]
    total_input = row["total_input"]
    presented = sum(counts[1] for counts in row["first_plans"].values())
    approved = sum(counts[0] for counts in row["first_plans"].values())
    metrics = {
        "turns": turns,
        "first_plans": presented,
        "quota": quota,
        "p/10%": (plans / quota * 10) if quota and plans is not None else None,
        "usd/%": (usd / quota) if quota else None,
        "plan1%": (approved / presented * 100) if presented else None,
        "usd/plan": (usd / plans) if plans else None,
        "turns/plan": (turns / plans) if plans else None,
        "ctx_k/turn": (total_input / turns / 1000) if turns else None,
        "hit%": (row["cache"] / total_input * 100) if total_input else None,
        "prem%": (row["usd_premium"] / usd * 100) if usd else None,
        "subagents": (row["usd_subagent"] / usd * 100) if usd else None,
    }
    for part, value in row["parts"].items():
        metrics[part] = (value / usd * 100) if usd else None
    for model in {*models, *row["model_usd"]}:
        cost = row["model_usd"].get(model, 0.0)
        metrics[f"{MODEL_KEY}{model}"] = (cost / usd * 100) if usd else None
    return metrics


def aggregate_week_sessions(turns, week_start):
    week_end = week_start + WEEK
    by_session = {}
    for turn in turns:
        if not (week_start <= turn["time"] < week_end):
            continue
        usage = turn["usage"]
        cost = pricing.turn_cost(turn["model"], usage, turn["time"])
        session = by_session.setdefault(
            turn["session_id"], {"turns": 0, "cold": 0, "ctx": 0, "usd": 0.0, "usd_premium": 0.0}
        )
        session["turns"] += 1
        if pricing.is_cold(usage):
            session["cold"] += 1
        session["ctx"] += pricing.total_input_tokens(usage)
        if cost is not None:
            session["usd"] += cost
            if pricing.is_premium(turn["model"]):
                session["usd_premium"] += cost
    return by_session
