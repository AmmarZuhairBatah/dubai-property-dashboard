"""Week 1: check the DLD transaction CSVs in data/raw/ before any cleaning.

Run:  python check_data.py
Uses DuckDB, so large files (500 MB+) are read without loading them into memory.
"""
from pathlib import Path
import sys

import duckdb

RAW = Path(__file__).parent / "data" / "raw"


def main() -> int:
    files = sorted(RAW.glob("*.csv"))
    if not files:
        print(f"FAIL: no CSV files in {RAW}.")
        return 1

    con = duckdb.connect()
    total = 0
    first_columns = None
    for f in files:
        src = f"read_csv_auto('{f.as_posix()}', sample_size=-1, all_varchar=true)"
        try:
            cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()]
            date_col = next((c for c in cols if "date" in c.lower()), None)
            if date_col:
                n, lo, hi, bad = con.execute(
                    f'SELECT count(*), min(try_cast("{date_col}" AS TIMESTAMP)), '
                    f'max(try_cast("{date_col}" AS TIMESTAMP)), '
                    f'count(*) FILTER (WHERE try_cast("{date_col}" AS TIMESTAMP) IS NULL) FROM {src}'
                ).fetchone()
            else:
                n, lo, hi, bad = con.execute(f"SELECT count(*), NULL, NULL, 0 FROM {src}").fetchone()
        except Exception as e:  # noqa: BLE001
            print(f"FAIL: could not read {f.name}: {e}")
            return 1
        total += n
        span = f"{lo:%Y-%m-%d} to {hi:%Y-%m-%d}" if lo else ""
        extra = f"  ({bad:,} unreadable dates)" if bad else ""
        print(f"{f.name}: {n:,} rows  {span}{extra}")
        if first_columns is None:
            first_columns = cols
        elif cols != first_columns:
            print(f"  WARNING: {f.name} has different columns from the first file")

    print(f"\nFiles: {len(files)}  Total rows: {total:,}")
    print("Columns:")
    for c in first_columns:
        print(f"  - {c}")
    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
