#!/usr/bin/env python3
"""Print weekly Claude Code and Antigravity usage ledgers, oldest week first.

Each tool gets its own section: a ledger, change tables, and the costliest
sessions of one week.

Each row is one Claude weekly quota window: a 7-day UTC span stepped back from
seven_day.resets_at in ~/.claude.json. Antigravity rows use the same windows.
Without that reset time, weeks start Monday 00:00 UTC. `week` is the window's
start date; a quota window starts at the reset's time of day, not midnight. The
last row is the current window, still filling.

Claude reads ~/.claude/projects transcripts. Antigravity reads the conversation
databases under ~/.gemini/antigravity*, has no local quota, lockout or
extra-usage data, and so omits locks, quota%, p/10%, prem%, usd/% and extra.

--weeks limits the ledger to its latest N rows, 0 for all; baselines, change
tables and the costliest table always use every week. --week DATE picks the week
the costliest table covers by the UTC date its window starts, the last full week
by default; a date that starts no week is an error. Output taller than the
terminal is paged through $PAGER (less when unset) unless --no-pager. Transcript
scans are cached in ~/.claude/usage-report-cache.db, which is rebuilt when
deleted.

Ledger columns:
  sess            top-level transcripts or conversations started. How much did
                  I use the tool?
  plans           complete pentimento plans from the same tool, started in the
                  week (created when never started). How much got done? A plan
                  finished later still counts in the week it began, so recent
                  rows can grow. "-" when pentimento cannot be read.
  out_M           output tokens in millions, thinking and subagents included,
                  one count per response. How much did the model write?
  read_M          cache-read input tokens in millions, same dedupe. How much
                  context did the model re-read?
  locks           limit windows hit, as 5h/wk counts: distinct limit type and
                  reset time among rate_limit errors, per-model weekly limits
                  counting as wk. Did I hit a limit, and which kind?
  quota%          weekly quota consumed, from ~/.claude/quota-log.jsonl:
                  readings split into segments wherever utilization drops (a
                  mid-window reset), each segment's peak summed; "-" with no
                  readings.
  p/10%           plans per 10 quota% points; "-" without quota%. What does a
                  plan cost in quota?
  hit%            cache-read tokens over all input tokens (fresh + read +
                  written). How much of the context was free to re-read?
  prem%           Opus and Fable families' share of usd. How much of the spend
                  rode the premium models?
  usd             API list-price-equivalent cost of every logged turn. Omits
                  auxiliary calls that are not logged, and surcharges for
                  non-standard speed, US inference and web search (warned when
                  a Claude transcript shows one).
  usd/%           usd per quota% point. If this drifts, quota is no longer
                  tracking API price: a promotion, a limit change, or a model
                  whose quota weight differs from its price.
  extra           extra-usage dollars spent in the week, from the undocumented
                  spend.used in quota-log.jsonl: each enabled reading's rise
                  over the previous enabled one, a drop counting as a monthly
                  reset. The first enabled reading counts in full unless it is
                  the first reading in the log that carries spend. "+" marks a
                  lower bound: a spend cap was hit after the week's last
                  enabled reading. "-" with no enabled readings.

Costliest sessions, one row per session, over the chosen week's turns:
  start           when the session began; "-" when unknown.
  project         the last directory name of the session's working directory.
  turns           responses in the week.
  cold            turns that read under half their input from cache.
  in_M            input tokens (fresh + read + written) summed over the week's
                  turns, in millions.
  wk%             the session's share of the week's usd.
  title           the session's title; "-" when it has none.
prem% and usd are the ledger's columns over the same turns.

Change tables compare, per metric, `baseline` (the median of the last four full
weeks), `last full` and `current` (the partial week). "!" marks a value that
moved from the median of the four weeks before it, never in a week of fewer than
20 turns, nor plan1% in a week of fewer than 10 first plans.

This week vs normal. p/10%, usd/% and hit% are the ledger's.
  usd/plan        usd per plan.
  turns/plan      responses per plan.
  ctx_k/turn      input tokens (fresh + read + written) per response, in
                  thousands.
  plan1%          share of sessions whose first presented plan (ExitPlanMode)
                  was approved, not revised or declined; Claude only. Sessions
                  that present no plan are not counted. Planner and prompt move
                  it together, so compare weeks and models, not absolutes.

First plan approved, by planning model: plan1%'s approved/presented counts for
the model that wrote each session's first plan, in the week it was presented.
baseline sums the last four full weeks; "-" means none. Counts, not
percentages: a week holds few plans per model. Omitted when there are none.

Where the usd went, % of usd: six shares of usd that sum to 100. re-reads is the
cost of cache-read tokens. growth is the input and cache-write cost of warm
turns, those that are not cold. cold idle is that cost for cold turns after a
gap over five minutes since the previous turn; cold bust is the same for a gap
of five minutes or less, or no previous turn. output is the cost of output
tokens. These five cover top-level turns; subagents is every subagent turn's
usd. lever names what shrinks a share, and is blank for growth and output.

Model share, % of usd: each model's share of usd, 0 in a week that spent
without it; a model with no share in any column is omitted.

A table wider than the terminal (80 columns when piped; COLUMNS overrides)
continues in further blocks.

Reading it: plans is the outcome, quota% the cost, p/10% the trend between
them. Compare full weeks; the current row is partial. Lockouts are the upgrade
signal, and repeated weekly ones matter most.

quota% and extra are lower bounds. Readings are sampled from a cache in
~/.claude.json when a hook fires, so the log may miss the true peak and p/10%
runs high.
"""
import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime

from helpfmt import ReflowFormatter
from usagelib import antigravity, claude, ledger, pager, render
from usagelib.warn import warn, warn_once

DEFAULT_WEEKS = 13
SOURCES = {"claude": claude.SOURCE, "antigravity": antigravity.SOURCE}


def whole_number(value):
    if not value.isdecimal():
        raise argparse.ArgumentTypeError("must be a whole number, 0 or more")
    return int(value)


def week_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a YYYY-MM-DD date") from None


def build_parser():
    summary, _, reference = __doc__.partition("\n\n")
    parser = argparse.ArgumentParser(description=summary, epilog=reference, formatter_class=ReflowFormatter)
    parser.add_argument(
        "--harness",
        choices=(*SOURCES, "all"),
        default="all",
        help="tool to report on; all omits tools without data",
    )
    parser.add_argument("--top", type=whole_number, default=5, help="costliest sessions to list for the chosen week (0 hides it)")
    parser.add_argument(
        "--weeks", type=whole_number, default=DEFAULT_WEEKS, help="latest ledger rows to show (0 shows all)"
    )
    parser.add_argument(
        "--week",
        type=week_date,
        metavar="YYYY-MM-DD",
        help="UTC start date of the week the costliest table covers (default: the last full week)",
    )
    parser.add_argument("--no-pager", action="store_true", help="print the report instead of paging it")
    return parser


def costliest_week(day, current_reset):
    """The week start whose UTC date is day, None when day is None."""
    if day is None:
        return None
    before = current_reset + (day - current_reset) // ledger.WEEK * ledger.WEEK
    for start in (before, before + ledger.WEEK):
        if start.date() == day.date() and start < current_reset:
            return start
    after = before + ledger.WEEK
    raise ValueError(f"no week starts on {day:%Y-%m-%d}; the week starts nearest it are {before:%Y-%m-%d} and {after:%Y-%m-%d}")


def load_week_reset(now):
    """The end of the current week: Claude's quota reset, else the next Monday."""
    try:
        reset = claude.load_current_reset()
    except (OSError, KeyError, json.JSONDecodeError, TypeError, ValueError) as e:
        warn(f"cannot read weekly reset time from {claude.CLAUDE_JSON}: {e}; weeks start Monday 00:00 UTC")
        return ledger.next_monday(now)
    return claude.roll_forward(reset, now)


def load_plan_times():
    """The plan start times by source, or None if pentimento cannot supply them."""
    try:
        return ledger.load_plan_times()
    except (FileNotFoundError, subprocess.CalledProcessError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
        warn_once(f"cannot read pentimento plans: {e}; plans show -")
        return None


def report_source(source, current_reset, selection, plans):
    """The source's section, or None if it has no data."""
    activity = source.loader()
    if not (activity.turns or activity.session_starts):
        return None
    plan_times = None if plans is None else plans.get(source.pentimento_source, [])
    first_boundary, rows = ledger.build_weeks(activity, plan_times, current_reset)
    return render.render_section(source, activity, first_boundary, rows, selection)


def main():
    parser = build_parser()
    args = parser.parse_args()
    names = list(SOURCES) if args.harness == "all" else [args.harness]
    current_reset = load_week_reset(datetime.now(UTC))
    try:
        selection = render.Selection(args.top, args.weeks, costliest_week(args.week, current_reset))
    except ValueError as e:
        parser.error(str(e))
    plans = load_plan_times()
    reports = (report_source(SOURCES[name], current_reset, selection, plans) for name in names)
    sections = [section for section in reports if section is not None]
    if not sections:
        sys.exit(f"usage-report.py: no usage data for {', '.join(names)}")
    pager.show("\n\n".join([*sections, render.render_legend()]), args.no_pager)


if __name__ == "__main__":
    sys.exit(main())
