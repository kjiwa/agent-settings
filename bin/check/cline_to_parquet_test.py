#!/usr/bin/env python3
"""Unit tests for bin/cline_to_parquet.py conversion and sanitization logic."""
import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BIN_DIR))

import cline_to_parquet as ctp
from help_output import assert_help_reflows, assert_usage_fits_in_color

try:
    import pyarrow
except ImportError:
    pyarrow = None


class ClineToParquetTests(unittest.TestCase):
    def test_utf8_safe_replaces_lone_surrogates(self):
        cleaned = ctp._utf8_safe("hello\ud800world")
        cleaned.encode("utf-8")
        self.assertTrue(cleaned.startswith("hello"))
        self.assertTrue(cleaned.endswith("world"))

    def test_drop_non_finite_strips_nan_and_inf(self):
        data = {"ok": 1.5, "bad": float("nan"), "nested": [1, float("inf"), {"a": -math.inf, "b": 2}]}
        cleaned = ctp._drop_non_finite(data)
        self.assertEqual(cleaned, {"ok": 1.5, "nested": [1, {"b": 2}]})
        json.dumps(cleaned, allow_nan=False)

    def test_block_types_and_tool_results_flag(self):
        msg = {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "step 1"},
                {"type": "text", "text": "hello"},
                {"type": "image", "mediaType": "image/png"},
                {"type": "media"},
                {"type": "file", "path": "a.txt", "content": "body"},
                {"type": "tool_use", "id": "t1", "name": "read", "input": {"p": "a", "bad": float("nan")}},
                {"type": "tool_result", "content": [{"type": "text", "text": "res"}, {"type": "image", "source": {"media_type": "image/jpeg"}}]},
            ],
        }
        without = json.loads(ctp.convert_message(msg, include_tool_results=False))
        self.assertEqual(without["reasoning_content"], "step 1")
        self.assertIn("[image: image/png]", without["content"])
        self.assertIn("[media elided]", without["content"])
        self.assertIn("[file: a.txt]\nbody", without["content"])
        self.assertNotIn("res", without["content"])
        self.assertEqual(without["tool_calls"][0]["function"]["name"], "read")
        self.assertEqual(json.loads(without["tool_calls"][0]["function"]["arguments"]), {"p": "a"})

        with_res = json.loads(ctp.convert_message(msg, include_tool_results=True))
        self.assertIn("res", with_res["content"])
        self.assertIn("[image: image/jpeg]", with_res["content"])

    def test_sent_at_fallbacks_and_empty_harness(self):
        with tempfile.TemporaryDirectory() as tmp:
            meta_path = Path(tmp) / "s1.json"
            msg_path = Path(tmp) / "s1.messages.json"
            msg_path.write_text(json.dumps({"messages": [{"role": "user", "content": "hi"}]}), encoding="utf-8")

            # Float string timestamp
            meta_path.write_text(json.dumps({"started_at": "1700000000.5", "prompt": "First line\nSecond"}), encoding="utf-8")
            row = ctp.convert_session(meta_path, msg_path, include_tool_results=False, harness=None)
            self.assertNotIn("harness", row)
            self.assertTrue(row["sent_at"].startswith("2023-11-14T22:13:20.500000+00:00"))
            self.assertEqual(json.loads(row["metadata"])["title"], "First line")

            # Bool started_at falls back to file mtime
            meta_path.write_text(json.dumps({"started_at": True}), encoding="utf-8")
            row2 = ctp.convert_session(meta_path, msg_path, include_tool_results=False, harness="cline")
            self.assertEqual(row2["harness"], "cline")
            self.assertIn("+00:00", row2["sent_at"])


# Without pyarrow, main() replaces this process with the cline-funes venv's python.
@unittest.skipIf(pyarrow is None, "pyarrow not installed")
class ClineExportTests(unittest.TestCase):
    def run_main(self, sessions_dir, output):
        argv = ["cline_to_parquet.py", "-s", str(sessions_dir), "-o", str(output)]
        stderr = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stderr(stderr):
            try:
                ctp.main()
            except SystemExit as e:
                return e.code, stderr.getvalue()
        return 0, stderr.getvalue()

    def test_missing_sessions_dir_exits_1_and_keeps_the_existing_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out" / "cline.parquet"
            output.parent.mkdir()
            output.write_bytes(b"good export")
            code, stderr = self.run_main(Path(tmp) / "missing", output)
            self.assertEqual(code, 1)
            self.assertIn("sessions directory", stderr)
            self.assertEqual(output.read_bytes(), b"good export")

    def test_missing_sessions_dir_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out" / "cline.parquet"
            code, _ = self.run_main(Path(tmp) / "missing", output)
            self.assertEqual(code, 1)
            self.assertFalse(output.parent.exists())

    def test_failed_write_leaves_the_export_and_no_partial_file(self):
        _pa, pq = ctp._import_pyarrow()

        def partial_write(table, where, *args, **kwargs):
            Path(where).write_bytes(b"partial")
            raise OSError("disk full")

        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp) / "sessions"
            sessions.mkdir()
            output = Path(tmp) / "out" / "cline.parquet"
            output.parent.mkdir()
            output.write_bytes(b"good export")
            with mock.patch.object(pq, "write_table", side_effect=partial_write), self.assertRaises(OSError):
                self.run_main(sessions, output)
            self.assertEqual(output.read_bytes(), b"good export")
            self.assertEqual([p.name for p in output.parent.iterdir()], ["cline.parquet"])

    def test_successful_write_replaces_the_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp) / "sessions"
            sessions.mkdir()
            output = Path(tmp) / "out" / "cline.parquet"
            code, _ = self.run_main(sessions, output)
            self.assertEqual(code, 0)
            self.assertEqual([p.name for p in output.parent.iterdir()], ["cline.parquet"])
            self.assertEqual(ctp._import_pyarrow()[1].read_table(output).num_rows, 0)


class ClineHelpTests(unittest.TestCase):
    def test_help_reflows_to_the_terminal_width(self):
        assert_help_reflows(
            self,
            BIN_DIR / "cline_to_parquet.py",
            options=("--sessions-dir", "--output", "--include-tool-results", "--harness", "--check"),
            terms=("text", "thinking", "tool_use", "tool_result", "image", "media", "file"),
        )

    def test_usage_fits_in_color(self):
        assert_usage_fits_in_color(self, BIN_DIR / "cline_to_parquet.py")


class ClineCollectTests(unittest.TestCase):
    def test_a_session_that_fails_to_convert_is_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            for sid in ("bad", "good"):
                session = Path(tmp) / sid
                session.mkdir()
                (session / f"{sid}.json").write_text("{}", encoding="utf-8")
                (session / f"{sid}.messages.json").write_text("[]", encoding="utf-8")

            def convert(meta_path, *_):
                if meta_path.stem == "bad":
                    raise RecursionError("too deep")
                return {"session_id": "good"}

            buf = io.StringIO()
            with mock.patch.object(ctp, "convert_session", convert), contextlib.redirect_stderr(buf):
                rows = ctp._collect_sessions(Path(tmp), False, None)
        self.assertEqual(rows, [{"session_id": "good"}])
        self.assertIn("skipping bad", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
