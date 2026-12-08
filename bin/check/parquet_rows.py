#!/usr/bin/env python3
"""Exit non-zero unless the Parquet file given as the sole argument holds exactly two rows."""
import sys

import pyarrow.parquet as pq


def main():
    table = pq.read_table(sys.argv[1])
    if len(table) != 2:
        sys.exit(f"Parquet file contains {len(table)} rows, expected 2")


if __name__ == "__main__":
    main()
