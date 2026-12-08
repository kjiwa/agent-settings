#!/usr/bin/env python3
"""Tests for bin/check/parquet_rows.py, which asserts the converted Parquet file holds two rows."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import pyarrow as pa
    import pyarrow.parquet as pq
except ImportError:
    pa = pq = None

SCRIPT = Path(__file__).resolve().parent / "parquet_rows.py"


def run_on(rows):
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "out.parquet"
        pq.write_table(pa.table({"n": list(range(rows))}), target)
        return subprocess.run([sys.executable, str(SCRIPT), str(target)], capture_output=True, text=True, check=False)


@unittest.skipIf(pq is None, "pyarrow not installed")
class ParquetRowsTests(unittest.TestCase):
    def test_two_rows_pass(self):
        self.assertEqual(run_on(2).returncode, 0)

    def test_other_row_counts_fail_with_the_count(self):
        for rows in (0, 3):
            done = run_on(rows)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn(f"Parquet file contains {rows} rows, expected 2", done.stderr)


if __name__ == "__main__":
    unittest.main()
