#!/usr/bin/env python3
"""Unit tests for bin/usagelib/; exits non-zero on failure."""
import contextlib
import importlib.util
import io
import json
import os
import pty
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
import unittest
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from help_output import assert_help_reflows, assert_usage_fits_in_color, help_text
from usagelib import antigravity, claude, ledger, pager, pricing, protobuf, render, warn

REPORT = Path(__file__).resolve().parent.parent / "usage-report.py"
SETTINGS = REPORT.parent.parent / "dot-claude" / "settings.json"
AUDITED = REPORT.parent.parent / "audited-models"


def make_usage(input_tokens=0, w5m=0, w1h=0, read=0, output=0):
    return {
        "input_tokens": input_tokens,
        "ephemeral_5m_input_tokens": w5m,
        "ephemeral_1h_input_tokens": w1h,
        "cache_read_input_tokens": read,
        "output_tokens": output,
    }


def varint(value):
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def pb(number, value):
    """Encode one field: an int as a varint, str or bytes as length-delimited."""
    if isinstance(value, int):
        return varint(number << 3) + varint(value)
    if isinstance(value, str):
        value = value.encode()
    return varint(number << 3 | 2) + varint(len(value)) + value


def generation(response_id, model, steps, input_tokens=0, output=0, write=0, read=0):  # noqa: PLR0913 -- independent test fixture fields
    counts = {2: input_tokens, 3: output, 4: write, 5: read}
    usage = b"".join(pb(n, v) for n, v in counts.items() if v) + pb(11, response_id)
    body = pb(4, usage) + pb(19, model)
    return pb(1, body) + pb(2, b"".join(varint(i) for i in steps)) + pb(4, "other")


def make_conversation(path, step_seconds, generations):
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("create table steps (idx integer primary key, metadata blob)")
        db.execute("create table gen_metadata (idx integer primary key, data blob)")
        db.executemany(
            "insert into steps values (?, ?)",
            [(i, pb(1, pb(1, s) + pb(2, 7))) for i, s in step_seconds.items()],
        )
        db.executemany("insert into gen_metadata values (?, ?)", list(enumerate(generations)))


def make_summaries(path, rows):
    """rows: (conversation id, title, workspace uris, parent id)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "create table conversation_summaries (conversation_id text primary key, title text,"
            " workspace_uris text, parent_conversation_id text)"
        )
        db.executemany("insert into conversation_summaries values (?, ?, ?, ?)", rows)


def make_gemini_dir(gemini):
    """A parent conversation with one subagent, also copied into a second data directory."""
    t0 = int(datetime(2026, 10, 1, 10, tzinfo=UTC).timestamp())
    app = gemini / "antigravity"
    make_conversation(
        app / "conversations" / "parent.db",
        {0: t0, 1: t0 + 60, 2: t0 + 600},
        [
            generation("r1", "gemini-4-neon", [1], input_tokens=100, output=20, read=300),
            pb(1, pb(4, pb(1, 5))),
            generation("r2", "claude-opus-5-5-medium", [2], input_tokens=10, output=30, write=40),
        ],
    )
    make_conversation(
        app / "conversations" / "child.db",
        {0: t0 + 120},
        [generation("r3", "gemini-3.8-flash-n", [0], input_tokens=50, output=5)],
    )
    make_summaries(
        app / "conversation_summaries.db",
        [
            ("parent", "Build it", json.dumps(["file:///work/my%20repo"]), ""),
            ("child", "", "", "parent"),
        ],
    )
    copy = gemini / "antigravity-cli" / "conversations" / "parent.db"
    copy.parent.mkdir(parents=True)
    shutil.copy(app / "conversations" / "parent.db", copy)
    make_summaries(gemini / "antigravity-cli" / "conversation_summaries.db", [("parent", "", "", "")])
    return datetime.fromtimestamp(t0, UTC)


LONG_TOKENS = ("X" * 200, "Q" * 150, "\u6f22" * 90)


def make_long_title_home(home, when):
    """Claude and Antigravity sessions at `when` with titles and project names too long
    for any tested width."""
    title_word, project_word, wide_word = LONG_TOKENS
    transcripts = home / ".claude" / "projects" / "p1"
    transcripts.mkdir(parents=True)
    claude_sessions = {
        "one": (f"/work/{project_word}", f"Unbreakable {title_word} end"),
        "two": ("/work/terraform-aws-keel", f"Wide {wide_word} title with several short words"),
    }
    for name, (cwd, title) in claude_sessions.items():
        lines = [
            {"type": "user", "timestamp": when.isoformat(), "cwd": cwd},
            {"type": "ai-title", "aiTitle": title},
            {
                "type": "assistant",
                "timestamp": when.isoformat(),
                "message": {
                    "id": name,
                    "model": "claude-sonnet-5-5",
                    "usage": {"input_tokens": 1000, "cache_read_input_tokens": 5000, "output_tokens": 700},
                },
            },
        ]
        (transcripts / f"{name}.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
        )
    app = home / ".gemini" / "antigravity"
    make_conversation(
        app / "conversations" / "long.db",
        {0: int(when.timestamp())},
        [generation("r1", "gemini-4-hydrogen", [0], input_tokens=900, output=800, read=700)],
    )
    summary = f"Antigravity {title_word} {wide_word} closing words"
    uris = json.dumps([f"file:///work/{project_word}"])
    make_summaries(app / "conversation_summaries.db", [("long", summary, uris, "")])


def report_env(tmp, home):
    """The environment for the report against home, with a pentimento that lists no plans."""
    fake = tmp / "bin" / "pentimento"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho '[]'\n", encoding="utf-8")
    fake.chmod(0o700)
    return dict(
        os.environ,
        HOME=str(home),
        PATH=f"{fake.parent}{os.pathsep}{os.environ['PATH']}",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONIOENCODING="utf-8",
    )


def make_report_runner(tmp, home):
    env = report_env(tmp, home)

    def run(*args, columns=140):
        return subprocess.run(
            [sys.executable, str(REPORT), *args],
            env=dict(env, COLUMNS=str(columns)),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    return run


def columns_used(line):
    return sum(
        0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1
        for c in line
    )


def words_without_long_tokens(text):
    for token in LONG_TOKENS:
        text = text.replace(token[0], "")
    return Counter(text.split())


def render_section_wide(source, turns, week_count):
    """A section without its costliest table, from turns in weeks starting 2026-10-01."""
    w0 = datetime(2026, 10, 1, tzinfo=UTC)
    activity = ledger.Activity([], turns, [], {}, [], [], [])
    rows = ledger.build_rows(w0, week_count, activity, [])
    with mock.patch.dict(os.environ, COLUMNS="200"):
        return render.render_section(source, activity, w0, rows, render.Selection(0, 0, w0))


def week_turn(week, model):
    return {
        "time": datetime(2026, 10, 1, 1, tzinfo=UTC) + week * ledger.WEEK,
        "session_id": f"s{week}",
        "is_subagent": False,
        "model": model,
        "usage": make_usage(input_tokens=1000, read=1000, output=100),
        "gap": None,
    }


class UsageReportTests(unittest.TestCase):
    def test_every_audited_model_is_configured(self):
        configured = json.loads(SETTINGS.read_text())["modelSettings"]
        self.assertEqual(sorted(set(AUDITED.read_text().split()) - set(configured)), [])

    def test_every_configured_model_is_priced(self):
        configured = json.loads(SETTINGS.read_text())["modelSettings"]
        self.assertEqual(sorted(set(configured) - set(pricing.PRICES)), [])

    def test_quota_segments_total(self):
        cases = {
            "rise": ([10, 30, 50], 50),
            "drop then rise": ([10, 60, 5, 20], 80),
            "single reading": ([7], 7),
            "flat after drop": ([40, 10, 10], 50),
        }
        for name, (readings, want) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(ledger.quota_segments_total(readings), want)

    def test_spend_accruals(self):
        on, off = True, False
        cases = {
            "rise": ([(1, 0.0, on), (2, 5.0, on), (3, 7.5, on)], [(2, 5.0), (3, 2.5)]),
            "monthly reset drop": ([(1, 20.0, on), (2, 3.0, on)], [(2, 3.0)]),
            "flat": ([(1, 4.0, on), (2, 4.0, on)], [(2, 0.0)]),
            "first line is baseline": ([(1, 9.0, on)], []),
            "disabled is not a reset": (
                [(1, 0.0, on), (2, 20.0, on), (3, 0.0, off), (4, 20.0, on)],
                [(2, 20.0), (4, 0.0)],
            ),
            "first enabled after disabled": ([(1, 0.0, off), (2, 17.89, on)], [(2, 17.89)]),
        }
        for name, (readings, want) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(ledger.spend_accruals(readings), want)

    def test_time_and_roll_forward(self):
        for value in (None, 5):
            with self.subTest(value=value), self.assertRaises(TypeError):
                ledger.parse_time(value)
        self.assertEqual(ledger.parse_time("2026-09-13"), datetime(2026, 9, 13, tzinfo=UTC))
        reset = datetime(2026, 9, 27, 16, tzinfo=UTC)
        now = datetime(2026, 10, 9, tzinfo=UTC)
        rolled = claude.roll_forward(reset, now)
        self.assertTrue(now < rolled <= now + timedelta(days=7))
        self.assertEqual(claude.roll_forward(reset, reset - timedelta(days=1)), reset)

    def test_sonnet_5_5_cache_read_price(self):
        self.assertAlmostEqual(pricing.turn_cost("claude-sonnet-5-5", make_usage(read=1_000_000)), 0.10)

    def test_haiku_5_5_price_tiers_on_prompt_tokens(self):
        short = {"input": 0.10, "output": 0.50, "read": 0.01, "write_5m": 0.125, "write_1h": 0.20}
        long = {"input": 0.50, "output": 2.50, "read": 0.05, "write_5m": 0.625, "write_1h": 1.00}
        cases = {
            "at threshold": (make_usage(input_tokens=100_000, output=1000), short),
            "fresh over": (make_usage(input_tokens=100_001, output=1000), long),
            "read over": (make_usage(read=100_001, output=1000), long),
            "5m writes over": (make_usage(w5m=100_001), long),
            "1h writes over": (make_usage(w1h=100_001), long),
            "summed over": (make_usage(input_tokens=40_000, read=30_000, w5m=20_000, w1h=10_001), long),
            "output does not count": (make_usage(input_tokens=1000, output=200_000), short),
        }
        for name, (u, prices) in cases.items():
            with self.subTest(name=name):
                want = (
                    u["input_tokens"] * prices["input"]
                    + u["ephemeral_5m_input_tokens"] * prices["write_5m"]
                    + u["ephemeral_1h_input_tokens"] * prices["write_1h"]
                    + u["cache_read_input_tokens"] * prices["read"]
                    + u["output_tokens"] * prices["output"]
                ) / 1_000_000
                turn = {"model": "claude-haiku-5-5", "usage": u}
                self.assertAlmostEqual(pricing.turn_cost(turn["model"], u), want, places=12)
                self.assertAlmostEqual(sum(pricing.cost_parts(turn, None).values()), want, places=12)

    def test_lockouts_count_distinct_type_and_reset(self):
        def rate_limit(minute, kind, resets_at, key="quotaLimits"):
            info = {"rateLimitType": kind, "resetsAt": resets_at}
            carrier = {"quotaLimits": info} if key == "quotaLimits" else {key: {"rate_limit_info": info}}
            return json.dumps({
                "type": "assistant",
                "timestamp": f"2026-10-01T10:{minute:02d}:00Z",
                "error": "rate_limit",
                "message": {
                    "id": f"m{minute}",
                    "content": [{"type": "text", "text": "You've hit your 5-hour limit"}],
                },
                **carrier,
            })

        files = {
            "a.jsonl": [rate_limit(5, "five_hour", 100), rate_limit(7, "five_hour", 200)],
            "b.jsonl": [
                rate_limit(3, "five_hour", 100),
                rate_limit(8, "seven_day", 100),
                rate_limit(9, "seven_day", 300, key="apiErrorParams"),
                rate_limit(10, "unknown_type", 400),
                rate_limit(11, "seven_day_opus", 100),
                rate_limit(12, "seven_day_sonnet", 500),
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "p1"
            proj.mkdir()
            for name, lines in files.items():
                (proj / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                _, _, lockouts, _, _ = claude.scan_transcripts(Path(tmp))
            self.assertEqual(
                sorted((when.minute, kind) for when, kind in lockouts),
                [(3, "5h"), (7, "5h"), (8, "wk"), (9, "wk"), (11, "wk"), (12, "wk")],
            )
            self.assertIn("unknown_type", buf.getvalue())

    def test_unpriced_usage_features_warn_once(self):
        plain = {"speed": "standard", "inference_geo": "global", "server_tool_use": {"web_search_requests": 0}}
        surcharged = {"speed": "fast", "inference_geo": "us", "server_tool_use": {"web_search_requests": 2}}
        cases = {
            "standard": ([plain, {"inference_geo": "not_available"}, {}], []),
            "surcharged": ([surcharged, surcharged], ["speed 'fast'", "inference_geo 'us'", "web searches"]),
        }
        for name, (usages, want) in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp) / "p1"
                proj.mkdir()
                lines = [
                    json.dumps({
                        "type": "assistant",
                        "timestamp": "2026-10-01T10:00:00Z",
                        "message": {"id": f"m{i}", "model": "claude-sonnet-5", "usage": usage},
                    })
                    for i, usage in enumerate(usages)
                ]
                (proj / "sess1.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
                buf = io.StringIO()
                with contextlib.redirect_stderr(buf):
                    claude.scan_transcripts(Path(tmp))
                warnings = buf.getvalue().splitlines()
                self.assertEqual(len(warnings), len(want), warnings)
                for feature, warning in zip(want, warnings):
                    self.assertIn(feature, warning)

    def test_load_plan_times_groups_by_source(self):
        plans = [
            {"source": "claude", "created": "2026-10-01", "started": "2026-10-02"},
            {"source": "antigravity", "created": "2026-10-03"},
            {"source": "cursor", "created": "2026-10-04"},
            {"source": "claude", "created": "2026-10-05"},
        ]
        with mock.patch.object(ledger.subprocess, "run") as run:
            run.return_value.stdout = json.dumps(plans)
            times = ledger.load_plan_times()
        self.assertEqual({source: [t.day for t in days] for source, days in times.items()}, {"claude": [2, 5], "antigravity": [3], "cursor": [4]})

    def test_is_cold(self):
        cases = {
            "nothing read": (make_usage(input_tokens=100), True),
            "read under half": (make_usage(input_tokens=51, w5m=50, read=100), True),
            "read exactly half": (make_usage(input_tokens=50, w1h=50, read=100), False),
            "read over half": (make_usage(input_tokens=99, read=100), False),
            "no input": (make_usage(output=5), False),
        }
        for name, (u, want) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(pricing.is_cold(u), want)

    def test_antigravity_model_prices(self):
        cases = {
            "gemini-4-carbon": (4.00, 20.00, 0.20),
            "gemini-4-neon": (3.00, 15.00, 0.15),
            "gemini-4-hydrogen": (1.50, 7.50, 0.075),
            "gemini-3.8-flash": (0.75, 3.75, 0.075),
            "claude-opus-4-6": (5.00, 25.00, 0.50),
            "claude-sonnet-4-6": (3.00, 15.00, 0.30),
        }
        before = datetime(2026, 11, 1, tzinfo=UTC)
        for model, (input_price, output_price, read_price) in cases.items():
            with self.subTest(model=model):
                u = make_usage(input_tokens=1_000_000, output=1_000_000, read=1_000_000)
                self.assertAlmostEqual(
                    pricing.turn_cost(model, u, before), input_price + output_price + read_price
                )

    def test_gemini_3_8_flash_price_follows_turn_time(self):
        u = make_usage(input_tokens=1_000_000, output=1_000_000, read=1_000_000)
        change = datetime(2027, 1, 1, tzinfo=UTC)
        cases = {
            "last second of 2026": (change - timedelta(seconds=1), 4.575),
            "first instant of 2027": (change, 9.15),
        }
        for name, (when, want) in cases.items():
            with self.subTest(name=name):
                turn = {"time": when, "model": "gemini-3.8-flash", "usage": u, "session_id": "s",
                        "is_subagent": False}
                self.assertAlmostEqual(pricing.turn_cost(turn["model"], u, when), want)
                self.assertAlmostEqual(sum(pricing.cost_parts(turn, None).values()), want)
                rows = ledger.build_rows(when, 1, ledger.Activity([], [turn], [], {}, [], [], []), [])
                self.assertAlmostEqual(rows[0]["usd"], want)
                self.assertAlmostEqual(ledger.aggregate_week_sessions([turn], when)["s"]["usd"], want)

    def test_gemini_4_cache_writes_cost_more_from_2027_01_12(self):
        change = datetime(2027, 1, 12, tzinfo=UTC)
        models = [m for m in pricing.PRICES if m.startswith("gemini-4-")]
        self.assertTrue(models)
        for model in models:
            base = pricing.PRICES[model]
            cases = {
                "input": ("input_tokens", base["input"], 1.25 * base["input"]),
                "5m write": ("w5m", base["input"], 1.25 * base["input"]),
                "1h write": ("w1h", base["input"], 1.25 * base["input"]),
                "read": ("read", base["read"], base["read"]),
                "output": ("output", base["output"], base["output"]),
            }
            for name, (kind, before, after) in cases.items():
                with self.subTest(model=model, name=name):
                    u = make_usage(**{kind: 1_000_000})
                    self.assertAlmostEqual(pricing.turn_cost(model, u, change - timedelta(seconds=1)), before)
                    self.assertAlmostEqual(pricing.turn_cost(model, u, change), after)

    def test_next_monday(self):
        cases = {
            "midweek": (datetime(2026, 11, 26, 9, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC)),
            "sunday night": (datetime(2026, 11, 29, 23, 59, tzinfo=UTC), datetime(2026, 11, 30, tzinfo=UTC)),
            "monday midnight": (datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 7, tzinfo=UTC)),
        }
        for name, (now, want) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(ledger.next_monday(now), want)

    def test_premium_models_are_those_listed_above_the_dearest_sonnet(self):
        dearest_sonnet = max(p["input"] for m, p in pricing.PRICES.items() if m.startswith("claude-sonnet-"))
        for model, prices in pricing.PRICES.items():
            if model.startswith("claude-"):
                with self.subTest(model=model):
                    self.assertEqual(pricing.is_premium(model), prices["input"] > dearest_sonnet)

    def test_turn_cost_and_unpriced_warning(self):
        sonnet_usage = make_usage(input_tokens=1000, w5m=2000, w1h=3000, read=4000, output=500)
        want = (1000 * 2.00 + 2000 * 2.50 + 3000 * 4.00 + 4000 * 0.20 + 500 * 10.00) / 1_000_000
        self.assertAlmostEqual(pricing.turn_cost("claude-sonnet-5", sonnet_usage), want, places=12)
        self.assertIsNotNone(pricing.turn_cost("claude-sonnet-5-5", sonnet_usage))
        self.assertTrue(pricing.is_premium("claude-opus-5-5"))
        self.assertTrue(pricing.is_premium("claude-fable-5-2"))
        self.assertFalse(pricing.is_premium("claude-sonnet-5-5"))
        self.assertIsNone(pricing.turn_cost("<synthetic>", make_usage(input_tokens=1)))

        buf = io.StringIO()
        try:
            with contextlib.redirect_stderr(buf):
                self.assertIsNone(pricing.turn_cost("some-unpriced-model", make_usage(input_tokens=1)))
        finally:
            warn.WARNED.discard("no pricing for model 'some-unpriced-model'; its cost is omitted")
        self.assertIn("no pricing for model", buf.getvalue())

        for model, prices in pricing.PRICES.items():
            u = make_usage(input_tokens=11, w5m=13, w1h=17, read=19, output=23)
            expected = (
                11 * prices["input"]
                + 13 * prices["write_5m"]
                + 17 * prices["write_1h"]
                + 19 * prices["read"]
                + 23 * prices["output"]
            ) / 1_000_000
            self.assertAlmostEqual(pricing.turn_cost(model, u), expected, places=12)

    def test_cost_parts(self):
        cases = {
            "warm": (make_usage(input_tokens=1000, read=2000, output=300), None, "growth"),
            "cold idle": (
                make_usage(input_tokens=999, w1h=3000, read=2000, output=300),
                timedelta(minutes=10),
                "cold idle",
            ),
            "cold bust, short gap": (
                make_usage(input_tokens=999, w5m=3000, read=2000, output=300),
                timedelta(minutes=1),
                "cold bust",
            ),
            "cold bust, no prior turn": (
                make_usage(input_tokens=999, w5m=3000, read=2000, output=300),
                None,
                "cold bust",
            ),
        }
        for name, (u, gap, want_bucket) in cases.items():
            with self.subTest(name=name):
                turn = {"model": "claude-sonnet-5", "usage": u}
                parts = pricing.cost_parts(turn, gap)
                self.assertAlmostEqual(sum(parts.values()), pricing.turn_cost(turn["model"], u), places=12)
                self.assertGreater(parts[want_bucket], 0)
                for other in {"growth", "cold idle", "cold bust"} - {want_bucket}:
                    self.assertEqual(parts[other], 0)

    def test_flagged_and_baseline_median(self):
        self.assertFalse(ledger.flagged(100.0, 125.0, False))
        self.assertFalse(ledger.flagged(125.0, 100.0, False))
        self.assertTrue(ledger.flagged(126.0, 100.0, False))
        self.assertFalse(ledger.flagged(30.0, 25.0, True))
        self.assertFalse(ledger.flagged(35.0, 25.0, True))
        self.assertTrue(ledger.flagged(35.1, 25.0, True))
        self.assertFalse(ledger.flagged(10.0, None, False))

        self.assertIsNone(ledger.baseline_median([]))
        self.assertEqual(ledger.baseline_median([10.0]), 10.0)
        self.assertEqual(ledger.baseline_median([10.0, 20.0, 30.0]), 20.0)
        self.assertEqual(ledger.baseline_median([1000.0, 1.0, 2.0, 3.0, 4.0]), 2.5)
        self.assertEqual(ledger.baseline_median([None, 10.0, None, 30.0]), 20.0)

    def test_short_model_name(self):
        self.assertEqual(pricing.short_model_name("claude-haiku-4-5-20251001"), "haiku-4-5")
        self.assertEqual(pricing.short_model_name("claude-sonnet-5-5"), "sonnet-5-5")

    def test_load_quota_and_spend_readings(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "quota.jsonl"
            log.write_text(
                "\n".join([
                    json.dumps({
                        "fetchedAtMs": 2000,
                        "seven_day": {"utilization": 40},
                        "spend": {"used": {"amount_minor": 1500, "exponent": 2}},
                    }),
                    json.dumps({
                        "fetchedAtMs": 1000,
                        "seven_day": {"utilization": 10},
                        "spend": {"used": {"amount_minor": 500, "exponent": 2}},
                    }),
                    json.dumps({"fetchedAtMs": 500}),
                    json.dumps({"fetchedAtMs": 600, "spend": {"enabled": None, "used": None}}),
                    json.dumps({
                        "fetchedAtMs": 3000,
                        "spend": {
                            "enabled": False,
                            "used": {"amount_minor": 0, "exponent": 2},
                            "limit": None,
                            "cap": None,
                            "disabled_reason": "x",
                        },
                        "extra_usage": {"is_enabled": False},
                    }),
                    "{bad-json",
                ]) + "\n",
                encoding="utf-8",
            )
            quota, spend = claude.load_quota_and_spend_readings(log)
            self.assertEqual(quota, [(1000, 10), (2000, 40)])
            self.assertEqual(
                spend,
                [(1000, 5.0, None), (2000, 15.0, None), (3000, 0.0, False)],
            )

    def test_scan_transcripts_skips_missing_timestamp_and_computes_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "p1"
            proj.mkdir()
            transcript = proj / "sess1.jsonl"
            transcript.write_text(
                "\n".join([
                    json.dumps({"type": "user", "timestamp": "2026-10-01T10:00:00Z", "cwd": "/work/repo"}),
                    json.dumps({"type": "ai-title", "aiTitle": "Fix bug"}),
                    json.dumps({"type": "assistant", "message": {"id": "m0", "model": "claude-sonnet-5"}}),
                    json.dumps({
                        "type": "assistant",
                        "timestamp": "2026-10-01T10:01:00Z",
                        "message": {
                            "id": "m1",
                            "model": "claude-sonnet-5",
                            "usage": {"input_tokens": 100, "output_tokens": 20},
                        },
                    }),
                    json.dumps({
                        "type": "assistant",
                        "timestamp": "2026-10-01T10:09:00Z",
                        "message": {
                            "id": "m2",
                            "model": "claude-sonnet-5",
                            "usage": {"input_tokens": 100, "output_tokens": 30},
                        },
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            starts, turns, lockouts, sessions, cap_lockouts = claude.scan_transcripts(Path(tmp))
            self.assertEqual(len(starts), 1)
            self.assertEqual(len(turns), 2)
            self.assertEqual(lockouts, [])
            self.assertEqual(cap_lockouts, [])
            self.assertEqual(sessions["sess1"]["title"], "Fix bug")
            ledger.compute_gaps(turns)
            by_out = {t["usage"]["output_tokens"]: t["gap"] for t in turns}
            self.assertIsNone(by_out[20])
            self.assertEqual(by_out[30], timedelta(minutes=8))

    def test_scan_transcripts_collects_spend_cap_lockouts(self):
        def rate_limit(minute, reason, text, kind="five_hour"):
            return json.dumps({
                "type": "assistant",
                "timestamp": f"2026-10-01T10:{minute:02d}:00Z",
                "error": "rate_limit",
                "quotaLimits": {
                    "overageDisabledReason": reason,
                    "rateLimitType": kind,
                    "resetsAt": minute,
                },
                "message": {"id": f"m{minute}", "content": [{"type": "text", "text": text}]},
            })

        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "p1"
            proj.mkdir()
            (proj / "sess1.jsonl").write_text(
                "\n".join([
                    rate_limit(1, "out_of_credits", "You've hit your session limit"),
                    rate_limit(2, "org_level_disabled_until", "You've hit your monthly spend limit"),
                    rate_limit(3, "org_level_disabled", "You've hit your weekly limit", "seven_day"),
                    json.dumps({
                        "type": "assistant",
                        "timestamp": "2026-10-01T10:04:00Z",
                        "error": "rate_limit",
                        "message": {"id": "m4"},
                    }),
                ]) + "\n",
                encoding="utf-8",
            )
            _, _, lockouts, _, cap_lockouts = claude.scan_transcripts(Path(tmp))
            self.assertEqual([t.minute for t in cap_lockouts], [1, 2])
            self.assertEqual([kind for _, kind in lockouts], ["5h", "5h", "wk"])

    def test_extra_lower_bound(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)

        def ms(moment):
            return int(moment.timestamp() * 1000)

        hour = timedelta(hours=1)
        cases = {
            "lockout after last enabled reading": ([(2 * hour, 5.0, True)], [3 * hour], "5.00+"),
            "lockout before last enabled reading": ([(2 * hour, 5.0, True)], [hour], "5.00"),
            "disabled reading after lockout": (
                [(2 * hour, 5.0, True), (4 * hour, 0.0, False)],
                [3 * hour],
                "5.00+",
            ),
            "no enabled reading": ([(2 * hour, 0.0, False)], [3 * hour], "-"),
            "lockout in another week": ([(2 * hour, 5.0, True)], [ledger.WEEK + hour], "5.00"),
        }
        for name, (readings, lockouts, want) in cases.items():
            with self.subTest(name=name):
                spend = [(ms(w0), None, None)] + [
                    (ms(w0 + offset), dollars, enabled) for offset, dollars, enabled in readings
                ]
                activity = ledger.Activity([], [], [], {}, [], spend, [w0 + offset for offset in lockouts])
                rows = ledger.build_rows(w0, 2, activity, [])
                cells = render.format_row(claude.SOURCE, w0, rows[0], is_current=False)
                self.assertEqual(cells[claude.SOURCE.ledger_columns.index("extra")], want)

    def test_build_rows_format_render_changes_and_costliest(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        w1 = w0 + ledger.WEEK
        w2 = w1 + ledger.WEEK
        turns = [
            {
                "time": w0 + timedelta(hours=1),
                "session_id": "s0",
                "is_subagent": False,
                "model": "claude-sonnet-5",
                "usage": make_usage(input_tokens=100_000, read=900_000, output=10_000),
                "gap": None,
            },
            {
                "time": w1 + timedelta(hours=1),
                "session_id": "s1",
                "is_subagent": False,
                "model": "claude-opus-5-5",
                "usage": make_usage(input_tokens=100_000, read=100_000, output=10_000),
                "gap": None,
            },
        ]
        sessions = {
            "s1": {"start": w1 + timedelta(hours=1), "cwd": "/work/proj", "title": "A" * 80}
        }
        row_activity = ledger.Activity(
            [w0 + timedelta(hours=1), w1 + timedelta(hours=1)],
            turns,
            [],
            {},
            [(int((w0 + timedelta(hours=3)).timestamp() * 1000), 10),
             (int((w1 + timedelta(hours=3)).timestamp() * 1000), 50)],
            [],
            [],
        )
        rows = ledger.build_rows(w0, 3, row_activity, [w0 + timedelta(hours=2), w1 + timedelta(hours=2)])
        formatted = render.format_row(claude.SOURCE, w2, rows[2], is_current=True)
        self.assertTrue(formatted[0].endswith("*"))
        self.assertIn("2026-10-15*", render.render_ledger(claude.SOURCE, [formatted], 140))

        # last_full (w1, p/10% = 0.20) must be compared against prior baseline (w0, p/10% = 1.00) and flagged.
        with mock.patch.object(ledger, "MIN_FLAG_TURNS", 1):
            changes = dict(render.render_changes(claude.SOURCE, rows, 140))["This week vs normal"]
        p10_line = next(ln for ln in changes.splitlines() if ln.startswith("p/10%"))
        self.assertIn("0.20!", p10_line)

        ranked = render.rank_costliest(turns, w1, top_n=5)
        costliest = render.render_costliest(claude.SOURCE, ranked, sessions, rows[1]["usd"], width=80)
        for line in costliest.splitlines():
            self.assertLessEqual(len(line), 80)
        self.assertNotIn("...", costliest)
        self.assertEqual(costliest.count("A"), 80)
        header, row = costliest.splitlines()[:2]
        self.assertTrue({"in_M", "prem%"} <= set(header.split()))
        self.assertNotIn("ctx_k", header)
        self.assertIn(" 0.20 ", row)
        self.assertIn("100.0", row)

    def test_protobuf_wire_reader(self):
        self.assertEqual(protobuf.parse(b"\x08\x96\x01"), {1: [150]})
        message = (
            pb(1, pb(4, pb(2, 7) + pb(11, "abc")))
            + pb(3, 1)
            + pb(3, 2)
            + varint(5 << 3 | 1) + b"12345678"
            + varint(6 << 3 | 5) + b"1234"
        )
        fields = protobuf.parse(message)
        self.assertEqual(fields[3], [1, 2])
        self.assertEqual((fields[5], fields[6]), ([b"12345678"], [b"1234"]))
        self.assertEqual(protobuf.lookup(message, 1, 4, 2), 7)
        self.assertEqual(protobuf.lookup(message, 1, 4, 11), b"abc")
        self.assertIsNone(protobuf.lookup(message, 1, 9, 2))
        self.assertEqual(protobuf.unpack_varints(varint(1) + varint(300)), [1, 300])
        broken = {
            "truncated varint": b"\x08\x96",
            "truncated bytes": b"\x0a\x05ab",
            "truncated fixed": b"\x0d12",
            "group wire type": b"\x0b",
        }
        for name, data in broken.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                protobuf.parse(data)
        with self.assertRaises(TypeError):
            protobuf.lookup(pb(1, 5), 1, 2)

    def test_antigravity_base_model_id(self):
        cases = {
            "claude-opus-5-5-medium": "claude-opus-5-5",
            "claude-opus-4-6-thinking": "claude-opus-4-6",
            "gemini-3.8-flash-n": "gemini-3.8-flash",
            "gemini-3.8-flash-tiered": "gemini-3.8-flash",
            "gemini-4-neon-high": "gemini-4-neon",
            "gemini-4-neon-low": "gemini-4-neon",
            "claude-opus-4-6-thinking-high": "claude-opus-4-6",
            "gemini-4-hydrogen": "gemini-4-hydrogen",
        }
        for model, want in cases.items():
            with self.subTest(model=model):
                self.assertEqual(antigravity.base_model_id(model), want)

    def test_antigravity_scan_attaches_subagents_and_counts_each_response_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            t0 = make_gemini_dir(Path(tmp))
            make_conversation(
                Path(tmp) / "antigravity" / "conversations" / "resend.db",
                {0: int(t0.timestamp()) + 900},
                [generation("r1", "gemini-4-neon", [0], input_tokens=100, output=20, read=300)],
            )
            starts, turns, sessions = antigravity.scan_conversations(Path(tmp))
        got = sorted(
            (t["time"] - t0, t["session_id"], t["is_subagent"], t["model"], t["usage"]) for t in turns
        )
        self.assertEqual(
            got,
            [
                (timedelta(seconds=60), "parent", False, "gemini-4-neon",
                 make_usage(input_tokens=100, read=300, output=20)),
                (timedelta(seconds=120), "parent", True, "gemini-3.8-flash",
                 make_usage(input_tokens=50, output=5)),
                (timedelta(seconds=600), "parent", False, "claude-opus-5-5",
                 make_usage(input_tokens=10, w5m=40, output=30)),
            ],
        )
        self.assertEqual(sorted(starts), [t0, t0 + timedelta(seconds=900)])
        self.assertEqual(
            sessions["parent"], {"title": "Build it", "cwd": "/work/my repo", "start": t0}
        )

    def test_antigravity_skips_unreadable_database_with_a_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_gemini_dir(Path(tmp))
            conversations = Path(tmp) / "antigravity" / "conversations"
            (conversations / "garbage.db").write_bytes(b"not a database" * 100)
            make_conversation(conversations / "badproto.db", {0: 1}, [b"\x0a\x05ab"])
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                _, turns, _ = antigravity.scan_conversations(Path(tmp))
        self.assertEqual(len(turns), 3)
        warnings = buf.getvalue().splitlines()
        self.assertEqual(len(warnings), 2, warnings)
        self.assertIn("badproto.db", warnings[0])
        self.assertIn("garbage.db", warnings[1])

    def test_antigravity_warns_about_generations_without_a_step_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "antigravity" / "conversations" / "untimed.db"
            make_conversation(
                path,
                {0: 1},
                [
                    generation("r1", "gemini-4-neon", [0], output=1),
                    generation("r2", "gemini-4-neon", [9], output=1),
                ],
            )
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                _, turns, _ = antigravity.scan_conversations(Path(tmp))
        self.assertEqual(len(turns), 1)
        self.assertIn("1 generation without a step time", buf.getvalue())

    def test_antigravity_reads_wal_database_without_wal_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            conversations = Path(tmp) / "antigravity" / "conversations"
            path = conversations / "a b#?.db"
            make_conversation(path, {0: 1}, [generation("r1", "gemini-4-neon", [0], output=1)])
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute("pragma journal_mode=wal")
                db.execute("pragma wal_checkpoint(truncate)")
            for suffix in ("-wal", "-shm"):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
            conversations.chmod(0o500)
            try:
                _, turns, _ = antigravity.scan_conversations(Path(tmp))
                self.assertEqual(os.listdir(conversations), [path.name])
            finally:
                conversations.chmod(0o700)
            self.assertEqual(len(turns), 1)

    def test_antigravity_reads_uncheckpointed_wal_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "antigravity" / "conversations" / "live.db"
            make_conversation(path, {0: 1}, [])
            with contextlib.closing(sqlite3.connect(path)) as writer:
                writer.execute("pragma journal_mode=wal")
                writer.execute("pragma wal_autocheckpoint=0")
                with writer:
                    writer.execute(
                        "insert into gen_metadata values (0, ?)",
                        (generation("r1", "gemini-4-neon", [0], output=1),),
                    )
                self.assertTrue(path.with_name("live.db-wal").exists())
                _, turns, _ = antigravity.scan_conversations(Path(tmp))
            self.assertEqual(len(turns), 1)

    def test_antigravity_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            t0 = make_gemini_dir(Path(tmp))
            starts, turns, sessions = antigravity.scan_conversations(Path(tmp))
        activity = ledger.Activity(starts, turns, [], sessions, [], [], [])
        ledger.compute_gaps(turns)
        reset = t0 + 2 * ledger.WEEK
        first_boundary, rows = ledger.build_weeks(activity, [t0], reset)
        self.assertEqual((first_boundary, len(rows)), (t0, 2))
        with mock.patch.dict(os.environ, COLUMNS="200"):
            text = render.render_section(antigravity.SOURCE, activity, first_boundary, rows, render.Selection(5, 0, first_boundary))
        lines = text.splitlines()
        self.assertEqual(lines[0], "Antigravity")
        self.assertEqual(lines[1].split(), ["week", "sess", "plans", "out_M", "read_M", "hit%", "usd"])
        labels = {line.split()[0] for line in lines if line}
        self.assertTrue({"usd/plan", "turns/plan", "ctx_k/turn", "hit%"} <= labels)
        self.assertFalse({"p/10%", "usd/%"} & labels)
        costliest = lines[lines.index(f"Costliest sessions, week of {t0:%Y-%m-%d}") + 1:]
        self.assertEqual(
            costliest[0].split(),
            ["start", "project", "turns", "cold", "in_M", "usd", "wk%", "title"],
        )
        self.assertIn("my repo", costliest[1])
        self.assertTrue(costliest[1].endswith("Build it"))

    def test_report_harness_without_claude_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            make_gemini_dir(home / ".gemini")
            run = make_report_runner(Path(tmp), home)
            for args in (("--harness", "antigravity"), ()):
                with self.subTest(args=args):
                    result = run(*args, "--weeks", "0")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines()[0], "Antigravity")
                    self.assertNotIn("Claude\n", result.stdout)
                    self.assertIn("weeks start Monday 00:00 UTC", result.stderr)
                    self.assertIn("2026-09-28", result.stdout)
            result = run("--harness", "claude")
            self.assertEqual(result.returncode, 1)
            self.assertIn("no usage data", result.stderr)
            null_reset = {"cachedUsageUtilization": {"utilization": {"seven_day": {"resets_at": None}}}}
            (home / ".claude.json").write_text(json.dumps(null_reset), encoding="utf-8")
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("weeks start Monday 00:00 UTC", result.stderr)

    def test_report_fits_the_width_and_keeps_every_value(self):
        last_full_week = ledger.next_monday(datetime.now(UTC)) - 2 * ledger.WEEK
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            make_long_title_home(home, last_full_week + timedelta(days=1))
            run = make_report_runner(Path(tmp), home)
            unbounded = run(columns=2000).stdout
            for title in ("Claude", "Antigravity"):
                self.assertIn(f"{title}\n", unbounded)
            for token in LONG_TOKENS:
                self.assertIn(token, unbounded)
            for width in (40, 80, 140):
                with self.subTest(width=width):
                    result = run(columns=width)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    out = result.stdout
                    self.assertEqual([l for l in out.splitlines() if columns_used(l) > width], [])
                    self.assertNotIn("...", out)
                    for token in LONG_TOKENS:
                        self.assertEqual(out.count(token[0]), unbounded.count(token[0]), token[0])
                    self.assertEqual(
                        words_without_long_tokens(unbounded) - words_without_long_tokens(out),
                        Counter(),
                    )
                    claude_ledger = out.split("This week vs normal")[0]
                    headers = [
                        column
                        for line in claude_ledger.splitlines()
                        if line.split()[:1] == ["week"]
                        for column in line.split()[1:]
                    ]
                    self.assertEqual(headers, list(claude.SOURCE.ledger_columns[1:]))
                    self.assertEqual(out.count("partial week"), 1)
                    self.assertTrue(out.rstrip().endswith("+ lower bound"))

    def test_display_width(self):
        cases = {"ascii": ("abc", 3), "wide": ("\u6f22a", 3), "combining": ("e\u0301", 1)}
        for name, (value, want) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(render.display_width(value), want)

    def test_render_table_layouts(self):
        cases = {
            "wraps the text column onto indented lines": (
                (["id", "title"], [["a", "one two three"], ["b", "abcdefghijklmn"]], set(), 14, True),
                ["id  title", "a   one two", "      three", "b   abcdefghij", "      klmn"],
            ),
            "splits an overlong word after a hyphen": (
                (["id", "title"], [["a", "abcd-efghijklm"]], set(), 14, True),
                ["id  title", "a   abcd-", "      efghijkl", "      m"],
            ),
            "stacks blocks repeating the first column": (
                (["week", "aa", "bb", "cc"], [["w1", "1", "2", "3"]], {0, 1, 2, 3}, 12, False),
                ["week  aa  bb", "  w1   1   2", "", "week  cc", "  w1   3"],
            ),
            "leaves rows with nothing to show out of a stacked block": (
                (["metric", "value", "lever"], [["a", "1", "do this"], ["b", "2", ""]], {1}, 16, True),
                ["metric  value", "a           1", "b           2", "", "metric  lever", "a       do this"],
            ),
            "pads wide characters by display width": (
                (["t", "n"], [["\u6f22\u5b57", "1"], ["ab", "2"]], set(), 20, False),
                ["t     n", "\u6f22\u5b57  1", "ab    2"],
            ),
        }
        for name, ((headers, rows, right_align, width, elastic_last), want) in cases.items():
            with self.subTest(name=name):
                got = render.render_table([headers, *rows], right_align, width, elastic_last=elastic_last)
                self.assertEqual(got.splitlines(), want)

    def test_change_table_levers_come_from_the_source(self):
        turns = [week_turn(0, "claude-sonnet-5-5")]
        claude_text = render_section_wide(claude.SOURCE, turns, 2)
        for lever in (
            "fewer turns, /clear between tasks",
            "resume within the cache TTL",
            "compaction, /model switches, mid-session config edits",
            "narrower subagent prompts",
        ):
            self.assertIn(lever, claude_text)
        antigravity_text = render_section_wide(antigravity.SOURCE, turns, 2)
        for lever in (
            "fewer turns, a new conversation between tasks",
            "resume within the cache TTL",
            "compaction, model switches, mid-session config edits",
            "narrower subagent prompts",
        ):
            self.assertIn(lever, antigravity_text)
        for command in ("/clear", "/model"):
            self.assertNotIn(command, antigravity_text)

    def test_change_table_counts_unused_weeks_in_model_baselines(self):
        turns = [week_turn(week, "claude-sonnet-5-5") for week in range(1, 6)]
        turns.append(week_turn(4, "claude-haiku-5-5"))
        lines = render_section_wide(claude.SOURCE, turns, 6).splitlines()
        [haiku] = [line.split() for line in lines if line.startswith("haiku-5-5")]
        self.assertEqual(haiku[1], "0.0")

    def test_change_tables_are_three_titled_tables_with_levers_only_in_the_cost_table(self):
        turns = [week_turn(week, "claude-sonnet-5-5") for week in range(4)]
        rows = ledger.build_rows(datetime(2026, 10, 1, tzinfo=UTC), 4, ledger.Activity([], turns, [], {}, [], [], []), [])
        tables = render.render_changes(claude.SOURCE, rows, 200)
        self.assertEqual([title for title, _ in tables], [
            "This week vs normal", "Where the usd went, % of usd", "Model share, % of usd",
        ])
        outcome, cost, models = (body.splitlines() for _, body in tables)
        self.assertNotIn("lever", outcome[0])
        self.assertNotIn("lever", models[0])
        self.assertIn("lever", cost[0])
        for line, label in zip(cost[1:], ("re-reads", "growth", "cold idle", "cold bust", "output", "subagents")):
            self.assertTrue(line.startswith(label), line)
        self.assertEqual([line.split()[0] for line in models[1:]], ["sonnet-5-5"])

    def test_change_tables_align_their_value_columns(self):
        turns = [week_turn(week, "claude-sonnet-5-5") for week in range(4)]
        rows = ledger.build_rows(datetime(2026, 10, 1, tzinfo=UTC), 4, ledger.Activity([], turns, [], {}, [], [], []), [])
        tables = render.render_changes(claude.SOURCE, rows, 200)
        starts = {body.splitlines()[0].index("baseline") for _, body in tables}
        self.assertEqual(len(starts), 1)

    def test_cost_shares_sum_to_100(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        turns = []
        for week in range(3):
            for hours, gap, subagent in ((1, None, False), (2, timedelta(minutes=2), False), (9, timedelta(hours=2), False), (10, None, True)):
                turns.append(dict(
                    week_turn(week, "claude-opus-5-5"), time=w0 + week * ledger.WEEK + timedelta(hours=hours),
                    gap=gap, is_subagent=subagent,
                    usage=make_usage(input_tokens=1000 * hours, read=100 * hours, w5m=500, output=300),
                ))
        rows = ledger.build_rows(w0, 3, ledger.Activity([], turns, [], {}, [], [], []), [])
        shares = [ledger.derive_metrics(rows[1])[name] for name, *_ in render.COST_ROWS]
        self.assertAlmostEqual(sum(shares), 100.0, places=6)
        cost = dict(render.render_changes(claude.SOURCE, rows, 200))["Where the usd went, % of usd"]
        shown = [float(line.split()[3].rstrip("!")) for line in cost.splitlines()[1:]]
        self.assertAlmostEqual(sum(shown), 100.0, delta=0.3)

    def test_change_table_omits_model_rows_empty_in_every_column(self):
        turns = [
            week_turn(0, "claude-opus-5-5"),
            week_turn(4, "claude-sonnet-5-5"),
            week_turn(5, "claude-haiku-5-5"),
        ]
        lines = render_section_wide(claude.SOURCE, turns, 6).splitlines()
        changes = lines[lines.index("This week vs normal") + 1:]
        labels = {line.split()[0] for line in changes if line}
        self.assertNotIn("opus-5-5", labels)
        self.assertTrue({"sonnet-5-5", "haiku-5-5", "cold"} <= labels)

    def test_legend_states_the_ledger_thresholds(self):
        with mock.patch.dict(os.environ, COLUMNS="200"), mock.patch.multiple(
            ledger, BASELINE_WEEKS=3, CHANGE_FLAG=0.5, SHARE_FLAG_POINTS=7.0
        ):
            legend = render.render_legend()
        self.assertEqual(
            legend.splitlines(),
            [
                "* partial week",
                "! moved from the median of the 3 weeks before it (>50%, shares >7 points)",
                "+ lower bound",
            ],
        )

def assistant_line(message_id=None, timestamp="2026-10-01T10:00:00Z", output=1, input_tokens=0, uuid=None):
    message = {"model": "claude-sonnet-5", "usage": {"input_tokens": input_tokens, "output_tokens": output}}
    if message_id:
        message["id"] = message_id
    entry = {"type": "assistant", "timestamp": timestamp, "message": message}
    if uuid:
        entry["uuid"] = uuid
    return json.dumps(entry)


def scan_lines(lines, name="p1/sess1.jsonl"):
    """Scan a transcript of lines, returning (scan result, warning lines)."""
    reset_warnings()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            result = claude.scan_transcripts(Path(tmp))
    return result, buf.getvalue().splitlines()


def reset_warnings():
    warn.WARNED.clear()


def plan_call(call_id, minute, model="claude-opus-5-5", entry_type="assistant", **extra):
    block = {"type": "tool_use", "id": call_id, "name": "ExitPlanMode", "input": {"plan": "p"}}
    entry = {"type": entry_type, "timestamp": f"2026-10-01T10:{minute:02d}:00Z", "message": {"id": f"m{call_id}", "content": [block]}}
    if model:
        entry["message"]["model"] = model
    return json.dumps({**entry, **extra})


def plan_result(call_id, minute, is_error=None):
    block = {"type": "tool_result", "tool_use_id": call_id}
    if is_error is not None:
        block["is_error"] = is_error
    return json.dumps({"type": "user", "timestamp": f"2026-10-01T10:{minute:02d}:00Z", "message": {"content": [block]}})


def first_plan_of(lines, name="p1/sess1.jsonl"):
    (_, _, _, sessions, _), _ = scan_lines([json.dumps({"type": "user", "timestamp": "2026-10-01T09:00:00Z", "cwd": "/a"}), *lines], name)
    plan = sessions["sess1"].get("first_plan")
    return plan and {**plan, "time": plan["time"].isoformat()}


class AuditFixTests(unittest.TestCase):
    def test_unpriced_turns_are_counted_and_named_under_the_ledger_when_shown(self):
        turns = [week_turn(0, "claude-sonnet-5-5"), *(week_turn(1, "mystery-model") for _ in range(3))]
        reset_warnings()
        with contextlib.redirect_stderr(io.StringIO()):
            text = render_section_wide(claude.SOURCE, turns, 3)
        legend = "turns on unpriced models: 3; usd columns exclude them"
        self.assertIn(legend, text)
        lines = text.splitlines()
        self.assertEqual(lines[lines.index(legend) - 1].split()[0], "2026-10-15*")
        self.assertNotIn("unpriced", render_section_wide(claude.SOURCE, turns[:1], 3))

    def test_the_unpriced_legend_counts_only_the_weeks_shown(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        turns = [week_turn(0, "mystery-model"), week_turn(1, "claude-sonnet-5-5"), week_turn(2, "claude-sonnet-5-5")]
        activity = ledger.Activity([], turns, [], {}, [], [], [])
        rows = ledger.build_rows(w0, 3, activity, [])
        with mock.patch.dict(os.environ, COLUMNS="200"), contextlib.redirect_stderr(io.StringIO()):
            text = render.render_section(claude.SOURCE, activity, w0, rows, render.Selection(0, 2, w0))
        self.assertNotIn("unpriced", text)

    def test_build_rows_computes_the_gaps_that_split_cold_idle_from_cold_bust(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        cold = make_usage(input_tokens=1000, output=100)
        turns = [
            {"time": w0 + timedelta(hours=hours), "session_id": "s", "is_subagent": False,
             "model": "claude-sonnet-5-5", "usage": cold}
            for hours in (1, 3)
        ]
        rows = ledger.build_rows(w0, 1, ledger.Activity([], turns, [], {}, [], [], []), [])
        self.assertGreater(rows[0]["parts"]["cold idle"], 0)
        self.assertGreater(rows[0]["parts"]["cold bust"], 0)

    def test_a_session_keeps_its_first_working_directory(self):
        (_, _, _, sessions, _), _ = scan_lines([
            json.dumps({"type": "user", "timestamp": "2026-10-01T09:00:00Z", "cwd": "/first"}),
            json.dumps({"type": "user", "timestamp": "2026-10-01T09:30:00Z", "cwd": "/second"}),
        ])
        self.assertEqual(sessions["sess1"]["cwd"], "/first")

    def test_a_costliest_session_without_spend_prints_dashes_like_the_ledger(self):
        session = {"turns": 1, "cold": 0, "ctx": 10, "usd": 0.0, "usd_premium": 0.0}
        cells = render._costliest_cells(session, {}, 0.0)
        self.assertEqual((cells["prem%"], cells["wk%"]), ("-", "-"))
        self.assertEqual(render._costliest_cells(dict(session, usd=1.0), {}, 0.0)["wk%"], "-")

    def test_extra_counts_the_first_spend_reading_only_as_a_baseline_even_after_lines_without_spend(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "quota-log.jsonl"
            log.write_text("".join(json.dumps(line) + "\n" for line in [
                {"fetchedAtMs": 1, "seven_day": {"utilization": 5}},
                {"fetchedAtMs": 2, "spend": {"used": {"amount_minor": 300}, "enabled": True}},
                {"fetchedAtMs": 3, "spend": {"used": {"amount_minor": 500}, "enabled": True}},
            ]), encoding="utf-8")
            _, spend = claude.load_quota_and_spend_readings(log)
        self.assertEqual([dollars for _, dollars in ledger.spend_accruals(spend)], [2.0])


class OutputFixTests(unittest.TestCase):
    def ledger_notes(self, activity, weeks=3):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        rows = ledger.build_rows(w0, weeks, activity, [])
        with mock.patch.dict(os.environ, COLUMNS="200"):
            text = render.render_section(claude.SOURCE, activity, w0, rows, render.Selection(0, 0, w0))
        return text.split("This week vs normal")[0]

    def test_the_ledger_explains_locks_and_quota_only_when_they_occur(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)
        bare = self.ledger_notes(ledger.Activity([], [week_turn(0, "claude-sonnet-5-5")], [], {}, [], [], []))
        for note in ("locks is 5h/wk", "quota% over 100"):
            self.assertNotIn(note, bare)
        lock = self.ledger_notes(ledger.Activity([], [], [(w0 + timedelta(hours=1), "5h")], {}, [], [], []))
        self.assertIn("locks is 5h/wk", lock)
        self.assertNotIn("quota%", lock.split("locks is")[1])
        ms = [int((w0 + timedelta(hours=h)).timestamp() * 1000) for h in (1, 2, 3)]
        low = self.ledger_notes(ledger.Activity([], [], [], {}, list(zip(ms, (20, 30, 40))), [], []))
        self.assertNotIn("quota% over 100", low)
        high = self.ledger_notes(ledger.Activity([], [], [], {}, list(zip(ms, (60, 10, 90))), [], []))
        self.assertIn("quota% over 100 sums the peak of each segment across a mid-window reset", high)

    def test_a_thin_week_is_not_flagged(self):
        def flagged_lines(last_full_turns):
            turns = [dict(week_turn(w, "claude-sonnet-5-5"), time=week_turn(w, "x")["time"] + timedelta(minutes=n))
                     for w in range(3) for n in range(25)]
            turns += [
                dict(week_turn(3, "claude-sonnet-5-5"), time=week_turn(3, "x")["time"] + timedelta(minutes=n),
                     usage=make_usage(input_tokens=1000, output=100))
                for n in range(last_full_turns)
            ]
            text = render_section_wide(claude.SOURCE, turns, 5)
            return [line for line in text.splitlines() if line.startswith("hit%")]

        [thin] = flagged_lines(ledger.MIN_FLAG_TURNS - 1)
        [thick] = flagged_lines(ledger.MIN_FLAG_TURNS)
        self.assertNotIn("!", thin)
        self.assertIn("!", thick)

    def test_help_states_the_flag_minimum(self):
        self.assertIn(f"fewer than {ledger.MIN_FLAG_TURNS} turns", " ".join(help_text(REPORT, 200).split()))

    def bold(self, **env):
        base = {"TERM": "xterm"}
        with mock.patch.dict(os.environ, {**base, **env}), mock.patch.object(render, "sys") as fake_sys:
            fake_sys.stdout.isatty.return_value = True
            return render.use_bold()

    def test_an_empty_no_color_does_not_disable_bold(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PAGER", None)
            os.environ.pop("NO_COLOR", None)
            self.assertTrue(self.bold())
            self.assertTrue(self.bold(NO_COLOR=""))
            self.assertFalse(self.bold(NO_COLOR="1"))

    def test_a_pager_other_than_less_gets_no_bold_codes(self):
        text = f"{pager.BOLD}Claude{pager.RESET}\nrow"
        fed = []
        with (
            mock.patch.object(pager, "should_page", return_value=True),
            mock.patch.object(pager, "_start", return_value=object()),
            mock.patch.object(pager, "_feed", side_effect=lambda proc, body: fed.append(body)),
        ):
            for raw in ("cat", "/usr/bin/less -R"):
                with mock.patch.dict(os.environ, {"PAGER": raw}):
                    pager.show(text)
        self.assertEqual(fed, ["Claude\nrow", text])


class FirstPlanTests(unittest.TestCase):
    def test_an_approved_first_plan_is_attributed_to_its_model_and_time(self):
        plan = first_plan_of([plan_call("t1", 1), plan_result("t1", 2, is_error=False)])
        self.assertEqual(plan, {"time": "2026-10-01T10:01:00+00:00", "model": "claude-opus-5-5", "approved": True})

    def test_a_plan_call_without_a_model_is_not_counted(self):
        self.assertIsNone(first_plan_of([plan_call("t1", 1, model=None), plan_result("t1", 2)]))

    def test_a_result_without_is_error_is_approved(self):
        self.assertTrue(first_plan_of([plan_call("t1", 1), plan_result("t1", 2)])["approved"])

    def test_a_revised_first_plan_counts_as_not_approved_even_when_a_later_plan_is(self):
        plan = first_plan_of([
            plan_call("t1", 1), plan_result("t1", 2, is_error=True),
            plan_call("t2", 3, model="claude-fable-5-2"), plan_result("t2", 4, is_error=False),
        ])
        self.assertEqual((plan["approved"], plan["model"]), (False, "claude-opus-5-5"))

    def test_repeated_ids_in_api_request_blob_entries_are_ignored(self):
        plan = first_plan_of([
            plan_call("t1", 0, model=None, entry_type="api-request-blob"),
            plan_call("t1", 1),
            plan_result("t1", 2, is_error=False),
        ])
        self.assertEqual((plan["time"], plan["model"]), ("2026-10-01T10:01:00+00:00", "claude-opus-5-5"))

    def test_a_session_without_a_plan_has_no_first_plan(self):
        self.assertIsNone(first_plan_of([assistant_line("m1")]))

    def test_a_plan_without_a_result_is_not_counted(self):
        self.assertIsNone(first_plan_of([plan_call("t1", 1)]))

    def test_sidechain_entries_are_skipped(self):
        plan = first_plan_of([plan_call("t0", 0, isSidechain=True), plan_call("t1", 1), plan_result("t1", 2, is_error=False)])
        self.assertEqual(plan["time"], "2026-10-01T10:01:00+00:00")

    def test_a_subagent_transcript_has_no_first_plan(self):
        self.assertIsNone(first_plan_of(
            [plan_call("t1", 1), plan_result("t1", 2, is_error=False)], name="p1/sess1/subagents/agent-1.jsonl"
        ))

    def test_the_tables_count_approved_over_presented_by_model_and_week(self):
        w0 = datetime(2026, 10, 1, tzinfo=UTC)

        def plan(week, model, approved):
            return {"time": w0 + week * ledger.WEEK + timedelta(hours=1), "model": model, "approved": approved}

        plans = [
            plan(0, "claude-opus-5-5", True), plan(0, "claude-opus-5-5", False), plan(1, "claude-opus-5-5", True),
            plan(2, "claude-fable-5-2", False), plan(2, "claude-opus-5-5", True), plan(3, "claude-opus-5-5", True),
        ]
        activity = ledger.Activity([], [week_turn(week, "claude-opus-5-5") for week in range(4)], [], {}, [], [], [], plans)
        rows = ledger.build_rows(w0, 4, activity, [])
        with mock.patch.object(ledger, "MIN_FLAG_TURNS", 1):
            thin = dict(render.render_changes(claude.SOURCE, rows, 100))["This week vs normal"]
            with mock.patch.object(ledger, "MIN_FLAG_PLANS", 1):
                tables = dict(render.render_changes(claude.SOURCE, rows, 100))
        [unflagged] = [line.split() for line in thin.splitlines() if line.startswith("plan1%")]
        self.assertEqual(unflagged[1:], ["50.0", "50.0", "100.0"])
        self.assertEqual(
            [line.split() for line in tables["First plan approved, by planning model"].splitlines()],
            [["metric", "baseline", "last", "full", "current"],
             ["fable-5-2", "0/1", "0/1", "-"],
             ["opus-5-5", "3/4", "1/1", "1/1"]],
        )
        [plan1] = [line.split() for line in tables["This week vs normal"].splitlines() if line.startswith("plan1%")]
        self.assertEqual(plan1[1:], ["50.0", "50.0!", "100.0!"])

    def test_no_plans_leave_the_table_out_and_antigravity_omits_the_row(self):
        rows = ledger.build_rows(datetime(2026, 10, 1, tzinfo=UTC), 2, ledger.Activity([], [week_turn(0, "gemini-4-neon")], [], {}, [], [], []), [])
        self.assertNotIn("First plan approved, by planning model", dict(render.render_changes(antigravity.SOURCE, rows, 100)))
        self.assertNotIn("plan1%", dict(render.render_changes(antigravity.SOURCE, rows, 100))["This week vs normal"])


class HelpTests(unittest.TestCase):
    def test_help_reflows_to_the_terminal_width(self):
        assert_help_reflows(
            self,
            REPORT,
            options=("--harness", "--top", "--weeks", "--week", "--no-pager", "{claude,antigravity,all}"),
            split="\n\n",
            terms=(
                "start", "project", "turns", "cold", "in_M", "wk%", "title", "usd/plan", "turns/plan", "ctx_k/turn",
                "sess", "plans", "out_M", "read_M", "locks", "quota%", "p/10%", "hit%", "prem%", "usd", "usd/%", "extra",
            ),
        )

    def test_options_print_before_the_reference(self):
        for columns in (40, 80):
            with self.subTest(columns=columns):
                text = help_text(REPORT, columns)
                reference = text.index("Each tool gets")
                for option in ("--harness", "--top", "--weeks", "--week", "--no-pager"):
                    listed = re.search(rf"^  {option}(\s|$)", text, re.MULTILINE)
                    self.assertIsNotNone(listed, option)
                    self.assertLess(listed.start(), reference, option)

    def test_usage_fits_in_color(self):
        assert_usage_fits_in_color(self, REPORT)


class RobustnessTests(unittest.TestCase):
    def test_antigravity_keeps_a_summary_whose_workspace_uris_is_malformed(self):
        for workspace_uris in ('"abc"', '{"a": 1}', "[1]", "5", "not json"):
            reset_warnings()
            with self.subTest(workspace_uris=workspace_uris), tempfile.TemporaryDirectory() as tmp:
                make_gemini_dir(Path(tmp))
                summaries = Path(tmp) / "antigravity" / "conversation_summaries.db"
                summaries.unlink()
                make_summaries(summaries, [("parent", "Build it", workspace_uris, "")])
                buf = io.StringIO()
                with contextlib.redirect_stderr(buf):
                    _, turns, sessions = antigravity.scan_conversations(Path(tmp))
                self.assertEqual(len(turns), 3)
                self.assertEqual(sessions["parent"]["title"], "Build it")
                self.assertNotIn("cwd", sessions["parent"])
                warnings = buf.getvalue().splitlines()
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn("workspace_uris", warnings[0])

    def test_antigravity_reads_empty_and_null_workspace_uris(self):
        for workspace_uris in (None, "", "[]", "null"):
            with self.subTest(workspace_uris=workspace_uris), tempfile.TemporaryDirectory() as tmp:
                make_gemini_dir(Path(tmp))
                summaries = Path(tmp) / "antigravity" / "conversation_summaries.db"
                summaries.unlink()
                make_summaries(summaries, [("parent", "Build it", workspace_uris, "")])
                buf = io.StringIO()
                with contextlib.redirect_stderr(buf):
                    _, _, sessions = antigravity.scan_conversations(Path(tmp))
                self.assertEqual(buf.getvalue(), "")
                self.assertEqual(sessions["parent"]["title"], "Build it")

    def test_scan_transcripts_skips_a_bad_timestamp_and_warns_once(self):
        (starts, turns, _, _, _), warnings = scan_lines([
            json.dumps({"type": "user", "timestamp": "garbage"}),
            assistant_line("m1", timestamp="not-a-time"),
            assistant_line("m2", timestamp="2026-13-45T00:00:00Z"),
            assistant_line("m3", timestamp=12345),
            assistant_line("m4", timestamp="2026-10-01T10:05:00Z", output=7),
        ])
        self.assertEqual([t["usage"]["output_tokens"] for t in turns], [7])
        self.assertEqual(len(starts), 1)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("timestamp", warnings[0])

    def test_load_quota_and_spend_readings_skips_bad_records_and_warns_once(self):
        reset_warnings()
        spend = {"used": {"amount_minor": 500, "exponent": None}}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "quota.jsonl"
            log.write_text(
                "\n".join([
                    json.dumps({"fetchedAtMs": 1000, "seven_day": {"utilization": 10}, "spend": spend}),
                    json.dumps({"fetchedAtMs": 1500, "seven_day": {"utilization": 15}, "spend": spend}),
                    json.dumps({"fetchedAtMs": None, "seven_day": {"utilization": 20}}),
                    json.dumps({"fetchedAtMs": None, "seven_day": {"utilization": 25}}),
                    json.dumps({"fetchedAtMs": 2000, "seven_day": {"utilization": 40}}),
                ]) + "\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                quota, spend_readings = claude.load_quota_and_spend_readings(log)
        self.assertEqual(quota, [(2000, 40)])
        self.assertEqual(spend_readings, [])
        warnings = buf.getvalue().splitlines()
        self.assertEqual(len(warnings), 2, warnings)
        self.assertIn("exponent", warnings[0])
        self.assertIn("fetchedAtMs", warnings[1])

    def test_load_quota_and_spend_readings_skips_malformed_shapes(self):
        reset_warnings()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "quota.jsonl"
            log.write_text(
                '{"fetchedAtMs": NaN, "seven_day": {"utilization": 5}}\n'
                '{"fetchedAtMs": true, "seven_day": {"utilization": 6}}\n'
                '{"fetchedAtMs": 1000, "spend": "x"}\n'
                '{"fetchedAtMs": 1500, "seven_day": "x"}\n'
                '{"fetchedAtMs": 2000, "seven_day": {"utilization": 40}}\n',
                encoding="utf-8",
            )
            with contextlib.redirect_stderr(io.StringIO()):
                quota, spend_readings = claude.load_quota_and_spend_readings(log)
        self.assertEqual(quota, [(2000, 40)])
        self.assertEqual(spend_readings, [])

    def test_scan_transcripts_skips_an_unreadable_transcript(self):
        reset_warnings()
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "p1" / "good.jsonl"
            good.parent.mkdir()
            good.write_bytes(
                assistant_line("m1", output=3).encode() + b"\n\xff\xfe not json\n{\"type\": \"assistant\", \"tim"
            )
            locked = Path(tmp) / "p2" / "locked.jsonl"
            locked.parent.mkdir()
            locked.write_text(assistant_line("m2", output=5) + "\n", encoding="utf-8")
            locked.chmod(0)
            (Path(tmp) / "p3").mkdir()
            (Path(tmp) / "p3" / "dir.jsonl").mkdir()
            buf = io.StringIO()
            try:
                with contextlib.redirect_stderr(buf):
                    _, turns, _, _, _ = claude.scan_transcripts(Path(tmp))
            finally:
                locked.chmod(0o600)
        self.assertEqual([t["usage"]["output_tokens"] for t in turns], [3])
        warnings = buf.getvalue().splitlines()
        self.assertEqual(len(warnings), 2, warnings)
        self.assertIn("locked.jsonl", warnings[0])
        self.assertIn("dir.jsonl", warnings[1])

    def test_scan_transcripts_counts_entries_without_an_id_individually(self):
        (_, turns, _, _, _), _ = scan_lines([
            assistant_line(output=4),
            assistant_line(output=6),
            assistant_line("m1", output=2),
            assistant_line("m1", output=5),
            assistant_line(uuid="u1", output=1),
            assistant_line(uuid="u1", output=9),
        ])
        self.assertEqual(sorted(t["usage"]["output_tokens"] for t in turns), [4, 5, 6, 9])

    def test_scan_transcripts_keeps_the_first_of_equal_responses(self):
        (_, turns, _, _, _), _ = scan_lines([
            assistant_line("m1", output=5, input_tokens=1),
            assistant_line("m1", output=5, input_tokens=2),
        ])
        self.assertEqual([t["usage"]["input_tokens"] for t in turns], [1])

    def test_keep_largest_keeps_the_first_of_equal_turns_and_the_first_time(self):
        def turn(minute, output):
            return {"time": datetime(2026, 10, 1, 10, minute, tzinfo=UTC), "usage": make_usage(output=output)}

        turns = {}
        ledger.keep_largest(turns, "k", turn(1, 5))
        ledger.keep_largest(turns, "k", turn(2, 5))
        self.assertEqual(turns["k"]["time"].minute, 1)
        ledger.keep_largest(turns, "k", turn(3, 6))
        self.assertEqual((turns["k"]["time"].minute, turns["k"]["usage"]["output_tokens"]), (1, 6))

    def test_warn_prints_every_call(self):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            warn.warn("same")
            warn.warn("same")
        self.assertEqual(buf.getvalue().splitlines(), ["usage-report.py: same"] * 2)

    def test_warn_once_prints_each_message_once(self):
        reset_warnings()
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            warn.warn_once("first")
            warn.warn_once("first")
            warn.warn_once("second")
        self.assertEqual(
            buf.getvalue().splitlines(), ["usage-report.py: first", "usage-report.py: second"]
        )

    def test_report_shows_plans_as_a_dash_when_pentimento_fails(self):
        for script in ("exit 1", "echo not-json", "echo '[{}]'"):
            with self.subTest(script=script), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp) / "home"
                make_gemini_dir(home / ".gemini")
                run = make_report_runner(Path(tmp), home)
                (Path(tmp) / "bin" / "pentimento").write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
                result = run("--harness", "antigravity")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("cannot read pentimento plans", result.stderr)
                lines = result.stdout.splitlines()
                header = lines[1].split()
                rows = [line.split() for line in lines[2:] if line[:2] == "20"]
                self.assertTrue(rows)
                for row in rows:
                    self.assertEqual(row[header.index("plans")], "-")

    def test_report_shows_plans_as_a_dash_when_pentimento_is_missing(self):
        spec = importlib.util.spec_from_file_location("usage_report_cli", REPORT)
        report = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(report)
        buf = io.StringIO()
        reset_warnings()
        with mock.patch.object(ledger.subprocess, "run", side_effect=FileNotFoundError("pentimento")), contextlib.redirect_stderr(buf):
            self.assertIsNone(report.load_plan_times())
            self.assertIsNone(report.load_plan_times())
        warnings = buf.getvalue().splitlines()
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("cannot read pentimento plans", warnings[0])

    def test_build_weeks_leaves_plans_unknown_without_plan_times(self):
        t0 = datetime(2026, 10, 1, 10, tzinfo=UTC)
        activity = ledger.Activity([t0], [], [], {}, [(1_000, 10)], [], [])
        _, rows = ledger.build_weeks(activity, None, t0 + ledger.WEEK)
        self.assertEqual([row["plans"] for row in rows], [None])
        self.assertIsNone(ledger.derive_metrics(rows[0])["p/10%"])
        self.assertEqual(render.format_row(claude.SOURCE, t0, rows[0], False)[2], "-")


def rate_limit_line(minute, resets_at=100, text="You've hit your 5-hour limit"):
    info = {"rateLimitType": "five_hour"}
    if resets_at is not None:
        info["resetsAt"] = resets_at
    return json.dumps({
        "type": "assistant",
        "timestamp": f"2026-10-01T10:{minute:02d}:00Z",
        "error": "rate_limit",
        "quotaLimits": info,
        "message": {"id": f"r{minute}", "content": [{"type": "text", "text": text}]},
    })


def write_transcripts(root):
    """Top-level, subagent and second-project transcripts that share a response id, a
    lockout window, and a session."""
    files = {
        "p1/sess1.jsonl": [
            json.dumps({"type": "user", "timestamp": "2026-10-01T09:00:00Z", "cwd": "/a"}),
            assistant_line("m1", timestamp="2026-10-01T10:05:00Z", output=3),
            assistant_line("m1", timestamp="2026-10-01T10:01:00Z", output=5),
            assistant_line(timestamp="2026-10-01T10:02:00Z", output=2),
            rate_limit_line(7),
            rate_limit_line(9, resets_at=None),
            rate_limit_line(11, resets_at=None, text="You hit your spend limit"),
            json.dumps({"type": "ai-title", "aiTitle": None}),
            json.dumps({"type": "user", "timestamp": "2026-10-01T09:30:00Z", "cwd": "/b"}),
        ],
        "p1/sess1/subagents/agent-1.jsonl": [
            json.dumps({"type": "user", "timestamp": "2026-10-01T08:00:00Z", "cwd": "/c"}),
            assistant_line("m1", timestamp="2026-10-01T10:03:00Z", output=9),
        ],
        "p2/sess2.jsonl": [
            assistant_line("m1", timestamp="2026-10-01T10:04:00Z", output=1),
            rate_limit_line(3),
            json.dumps({"type": "ai-title", "aiTitle": "Second"}),
        ],
    }
    for name, lines in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def counting_extract():
    return mock.patch.object(claude.transcript, "extract_file", wraps=claude.transcript.extract_file)


def quiet_scan(projects, *cache):
    reset_warnings()
    with contextlib.redirect_stderr(io.StringIO()):
        return claude.scan_transcripts(projects, *cache)


class ScanCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(reset_warnings)
        self.root = Path(self._tmp.name)
        self.projects = self.root / "projects"
        write_transcripts(self.projects)
        self.cache = self.root / "cache.db"

    def test_the_scan_has_the_expected_content_uncached(self):
        starts, turns, lockouts, sessions, cap_lockouts = quiet_scan(self.projects)
        self.assertEqual(sorted(t["usage"]["output_tokens"] for t in turns), [2, 9])
        self.assertEqual(sorted(t.minute for t, _ in lockouts), [3, 9, 11])
        self.assertEqual([t.minute for t in cap_lockouts], [11])
        self.assertEqual(sessions["sess1"], {"cwd": "/a", "title": None, "start": starts[0]})
        self.assertEqual(sessions["sess2"]["title"], "Second")
        self.assertEqual(len(starts), 2)

    def test_a_second_scan_reads_no_transcript_and_matches_the_uncached_scan(self):
        uncached = quiet_scan(self.projects)
        self.assertEqual(quiet_scan(self.projects, self.cache), uncached)
        with counting_extract() as extract:
            self.assertEqual(quiet_scan(self.projects, self.cache), uncached)
        self.assertEqual(extract.call_count, 0)

    def test_the_cache_file_is_owner_only(self):
        quiet_scan(self.projects, self.cache)
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o600)
        self.cache.chmod(0o644)
        (self.projects / "p2" / "sess2.jsonl").unlink()
        quiet_scan(self.projects, self.cache)
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o600)

    def test_an_appended_file_is_read_again(self):
        quiet_scan(self.projects, self.cache)
        with (self.projects / "p2" / "sess2.jsonl").open("a", encoding="utf-8") as f:
            f.write(assistant_line("m9", output=40) + "\n")
        with counting_extract() as extract:
            _, turns, _, _, _ = quiet_scan(self.projects, self.cache)
        self.assertEqual(extract.call_count, 1)
        self.assertIn(40, [t["usage"]["output_tokens"] for t in turns])

    def test_a_deleted_file_disappears_and_is_dropped_from_the_cache(self):
        quiet_scan(self.projects, self.cache)
        (self.projects / "p2" / "sess2.jsonl").unlink()
        _, _, lockouts, sessions, _ = quiet_scan(self.projects, self.cache)
        self.assertEqual(sorted(t.minute for t, _ in lockouts), [7, 9, 11])
        self.assertNotIn("sess2", sessions)
        with closing(sqlite3.connect(self.cache)) as db:
            paths = [row[0] for row in db.execute("SELECT path FROM transcripts")]
        self.assertEqual(len(paths), 2)

    def test_a_changed_fingerprint_reads_everything(self):
        quiet_scan(self.projects, self.cache)
        with counting_extract() as extract, mock.patch.object(claude.scancache, "fingerprint", return_value="other"):
            quiet_scan(self.projects, self.cache)
        self.assertEqual(extract.call_count, 3)

    def test_warnings_replay_on_a_cached_run(self):
        path = self.projects / "p1" / "sess1.jsonl"
        usage = {"input_tokens": 1, "output_tokens": 1, "speed": "fast"}
        entry = {"type": "assistant", "timestamp": "2026-10-01T10:00:00Z", "message": {"id": "f", "model": "claude-sonnet-5", "usage": usage}}
        path.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        outputs = []
        for _ in range(2):
            reset_warnings()
            buf = io.StringIO()
            with contextlib.redirect_stderr(buf):
                claude.scan_transcripts(self.projects, self.cache)
            outputs.append(buf.getvalue())
        self.assertIn("speed 'fast'", outputs[0])
        self.assertEqual(outputs[0], outputs[1])

    def test_a_corrupt_cache_is_rebuilt(self):
        uncached = quiet_scan(self.projects)
        self.cache.write_bytes(b"this is not a database" * 100)
        buf = io.StringIO()
        reset_warnings()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(claude.scan_transcripts(self.projects, self.cache), uncached)
        self.assertEqual(len(buf.getvalue().splitlines()), 1, buf.getvalue())
        with counting_extract() as extract:
            self.assertEqual(quiet_scan(self.projects, self.cache), uncached)
        self.assertEqual(extract.call_count, 0)

    def test_an_unwritable_cache_leaves_the_result_and_makes_no_directory(self):
        uncached = quiet_scan(self.projects)
        cache = self.root / "missing" / "cache.db"
        buf = io.StringIO()
        reset_warnings()
        with contextlib.redirect_stderr(buf):
            self.assertEqual(claude.scan_transcripts(self.projects, cache), uncached)
        notes = buf.getvalue().splitlines()
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("cannot update scan cache", notes[0])
        self.assertFalse(cache.parent.exists())

    def test_a_transcript_that_fails_mid_read_contributes_nothing(self):
        def broken(path):
            yield json.loads(assistant_line("late", output=77))
            raise OSError("input/output error")

        buf = io.StringIO()
        reset_warnings()
        with mock.patch.object(claude.transcript, "read_jsonl", broken), contextlib.redirect_stderr(buf):
            starts, turns, lockouts, sessions, cap_lockouts = claude.scan_transcripts(self.projects)
        self.assertEqual((starts, turns, lockouts, sessions, cap_lockouts), ([], [], [], {}, []))
        self.assertEqual(len(buf.getvalue().splitlines()), 3)

    def test_the_report_runs_pentimento_once_for_two_sources(self):
        home = self.root / "home"
        make_long_title_home(home, datetime.now(UTC) - timedelta(days=9))
        run = make_report_runner(self.root, home)
        calls = self.root / "calls"
        (self.root / "bin" / "pentimento").write_text(f"#!/bin/sh\necho x >> {calls}\necho '[]'\n", encoding="utf-8")
        result = run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Antigravity\n", result.stdout)
        self.assertIn("Claude\n", result.stdout)
        self.assertEqual(len(calls.read_text().splitlines()), 1)


def make_weekly_home(home, days_ago):
    """One Claude session per entry of days_ago, so the ledger spans several weeks."""
    transcripts = home / ".claude" / "projects" / "p1"
    transcripts.mkdir(parents=True)
    now = datetime.now(UTC)
    for days in days_ago:
        when = (now - timedelta(days=days, minutes=5)).isoformat()
        lines = [
            {"type": "user", "timestamp": when, "cwd": f"/work/proj{days}"},
            {"type": "ai-title", "aiTitle": f"Title {days}"},
            {
                "type": "assistant",
                "timestamp": when,
                "message": {
                    "id": f"m{days}",
                    "model": "claude-sonnet-5-5",
                    "usage": {"input_tokens": 1000, "cache_read_input_tokens": 5000, "output_tokens": 700},
                },
            },
        ]
        (transcripts / f"s{days}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def week_start(weeks_back):
    return ledger.next_monday(datetime.now(UTC)) - (weeks_back + 1) * ledger.WEEK


def ledger_rows(out):
    return [line for line in out.split("This week vs normal")[0].splitlines() if re.match(r"\s*\d{4}-\d\d-\d\d", line)]


class NavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        make_weekly_home(self.home, [0, 9, 23, 30])
        self.run_report = make_report_runner(self.root, self.home)

    def test_weeks_limits_only_the_ledger_rows(self):
        everything = self.run_report("--harness", "claude", "--weeks", "0")
        total = len(ledger_rows(everything.stdout))
        self.assertGreater(total, 3)
        self.assertEqual(everything.stdout.splitlines()[0], "Claude")
        limited = self.run_report("--harness", "claude", "--weeks", "2")
        self.assertEqual(limited.returncode, 0, limited.stderr)
        self.assertEqual(len(ledger_rows(limited.stdout)), 2)
        self.assertEqual(limited.stdout.splitlines()[0], f"Claude, last 2 of {total} weeks")
        after_ledger = lambda out: out.split("This week vs normal", 1)[1]
        self.assertEqual(after_ledger(limited.stdout), after_ledger(everything.stdout))
        default = self.run_report("--harness", "claude")
        self.assertEqual(default.stdout.splitlines()[0], "Claude")

    def test_a_negative_weeks_is_an_argument_error(self):
        result = self.run_report("--weeks", "-1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--weeks", result.stderr)

    def test_a_weeks_that_is_not_a_number_is_an_argument_error(self):
        result = self.run_report("--weeks", "ten")
        self.assertEqual(result.returncode, 2)
        self.assertIn("whole number", result.stderr)
        self.assertNotIn("whole_number", result.stderr)

    def test_a_negative_top_is_an_argument_error(self):
        result = self.run_report("--top", "-1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--top", result.stderr)

    def test_a_week_that_has_not_started_is_an_argument_error(self):
        result = self.run_report("--week", f"{week_start(-1):%Y-%m-%d}")
        self.assertEqual(result.returncode, 2)
        self.assertIn("no week starts on", result.stderr)

    def test_without_a_full_week_the_costliest_table_is_omitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            make_weekly_home(home, [0])
            result = make_report_runner(Path(tmp), home)("--harness", "claude")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(ledger_rows(result.stdout)), 1)
        self.assertNotIn("Costliest sessions", result.stdout)

    def test_week_selects_the_current_week_and_marks_it_partial(self):
        current = week_start(0)
        result = self.run_report("--harness", "claude", "--week", f"{current:%Y-%m-%d}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"Costliest sessions, week of {current:%Y-%m-%d} (partial)", result.stdout)
        self.assertIn("proj0", result.stdout)
        default = self.run_report("--harness", "claude").stdout
        self.assertIn(f"Costliest sessions, week of {week_start(1):%Y-%m-%d}\n", default)
        self.assertNotIn("(partial)", default)

    def test_week_before_the_data_has_no_sessions(self):
        result = self.run_report("--harness", "claude", "--week", f"{week_start(40):%Y-%m-%d}")
        self.assertEqual(result.returncode, 0, result.stderr)
        heading, body = result.stdout.split("Costliest sessions, week of ")[1].split("\n", 1)
        self.assertEqual(heading, f"{week_start(40):%Y-%m-%d}")
        self.assertTrue(body.startswith("(no sessions)"))

    def test_a_date_that_starts_no_week_names_the_week_starts_around_it(self):
        result = self.run_report("--week", "2026-01-01")
        self.assertEqual(result.returncode, 2)
        self.assertIn("2025-12-29", result.stderr)
        self.assertIn("2026-01-05", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_a_malformed_week_is_an_argument_error(self):
        result = self.run_report("--week", "last-tuesday")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--week", result.stderr)


def read_until_closed(fd, chunks):
    """Collect what a pty master yields; a pty holds only a few KB, so it must be drained while the child runs."""
    while True:
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            return
        if not chunk:
            return
        chunks.append(chunk)


class PagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        home = self.root / "home"
        make_weekly_home(home, [0, 9])
        self.env = report_env(self.root, home)
        self.record = self.root / "pager-input"
        stub = self.root / "stub-pager"
        stub.write_text(f"#!/bin/sh\ncat > {self.record}\n", encoding="utf-8")
        stub.chmod(0o700)
        self.env["PAGER"] = str(stub)

    def run_on_pty(self, lines, *args):
        """The report's own output on a terminal `lines` tall, and what the pager received."""
        master, slave = pty.openpty()
        env = dict(self.env, LINES=str(lines), COLUMNS="100")
        shown = []
        proc = subprocess.Popen(
            [sys.executable, str(REPORT), "--harness", "claude", *args],
            env=env, stdin=subprocess.DEVNULL, stdout=slave, stderr=subprocess.PIPE,
        )
        os.close(slave)
        drain = threading.Thread(target=read_until_closed, args=(master, shown))
        drain.start()
        _, stderr = proc.communicate()
        drain.join()
        os.close(master)
        self.assertEqual(proc.returncode, 0, stderr)
        paged = self.record.read_text(encoding="utf-8") if self.record.exists() else None
        return b"".join(shown).decode(), paged

    def test_a_report_taller_than_the_terminal_goes_to_the_pager(self):
        shown, paged = self.run_on_pty(10)
        self.assertEqual(shown, "")
        self.assertIn("Costliest sessions", paged)
        self.assertTrue(paged.rstrip().endswith("+ lower bound"))

    def test_no_pager_prints_to_the_terminal(self):
        shown, paged = self.run_on_pty(10, "--no-pager")
        self.assertIsNone(paged)
        self.assertIn("Costliest sessions", shown)

    def test_a_report_that_fits_the_terminal_is_printed(self):
        shown, paged = self.run_on_pty(500)
        self.assertIsNone(paged)
        self.assertIn("Costliest sessions", shown)

    def test_piped_output_is_not_paged(self):
        result = subprocess.run(
            [sys.executable, str(REPORT), "--harness", "claude"],
            env=dict(self.env, LINES="10"), capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.record.exists())
        self.assertIn("Costliest sessions", result.stdout)


if __name__ == "__main__":
    unittest.main()
