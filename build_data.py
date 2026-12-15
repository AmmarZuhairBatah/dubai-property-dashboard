"""Week 2: build data/sales.parquet from the raw DLD transaction CSVs.

Keeps residential SALES of flats and villas from 2023-01-01 onwards,
with a positive price and size and 1,000-200,000 AED per sq m. Run:  python build_data.py
"""
from pathlib import Path
import sys

import duckdb

ROOT = Path(__file__).parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "sales.parquet"
START = "2023-01-01"


def main() -> int:
    files = sorted(RAW.glob("transactions_*.csv"))
    if not files:
        print(f"FAIL: no transactions_*.csv files in {RAW}")
        return 1
    file_list = ", ".join(f"'{f.as_posix()}'" for f in files)
    con = duckdb.connect()
    con.execute(f"CREATE VIEW raw AS SELECT * FROM read_csv_auto([{file_list}], union_by_name=true, all_varchar=true)")

    # Show the labels so filters can be checked against the real data.
    for col in ["trans_group_en", "property_usage_en", "property_type_en", "property_sub_type_en", "reg_type_en"]:
        rows = con.execute(f"SELECT {col}, count(*) n FROM raw GROUP BY 1 ORDER BY n DESC LIMIT 8").fetchall()
        print(f"{col}: " + "; ".join(f"{v} ({n:,})" for v, n in rows))

    con.execute(f"""
        CREATE TABLE sales AS
        SELECT
            transaction_id,
            CAST(try_cast(instance_date AS TIMESTAMP) AS DATE)      AS sale_date,
            procedure_name_en                                       AS procedure,
            reg_type_en                                             AS registration,   -- Off-Plan / Existing
            area_name_en                                            AS area,
            CASE WHEN property_type_en = 'Villa' OR property_sub_type_en = 'Villa'
                 THEN 'Villa' ELSE 'Flat' END                       AS property_type,
            rooms_en                                                AS rooms,
            try_cast(procedure_area AS DOUBLE)                      AS size_sqm,
            try_cast(actual_worth AS DOUBLE)                        AS price_aed,
            try_cast(actual_worth AS DOUBLE) / try_cast(procedure_area AS DOUBLE) AS price_per_sqm,
            has_parking,
            project_name_en                                         AS project,
            master_project_en                                       AS master_project,
            nearest_metro_en                                        AS nearest_metro,
            nearest_mall_en                                         AS nearest_mall,
            nearest_landmark_en                                     AS nearest_landmark
        FROM raw
        WHERE trans_group_en = 'Sales'
          AND property_usage_en = 'Residential'
          AND (property_sub_type_en IN ('Flat', 'Villa') OR property_type_en = 'Villa')  -- many villas have no sub-type
          AND try_cast(instance_date AS TIMESTAMP) >= TIMESTAMP '{START}'
          AND try_cast(actual_worth AS DOUBLE) > 0
          AND try_cast(procedure_area AS DOUBLE) > 0
          AND try_cast(actual_worth AS DOUBLE) / try_cast(procedure_area AS DOUBLE) BETWEEN 1000 AND 200000  -- drop ~0.14% entry errors
    """)
    con.execute("DELETE FROM sales WHERE transaction_id IN (SELECT transaction_id FROM sales GROUP BY 1 HAVING count(*) > 1) "
                "AND rowid NOT IN (SELECT min(rowid) FROM sales GROUP BY transaction_id)")

    n, lo, hi = con.execute("SELECT count(*), min(sale_date), max(sale_date) FROM sales").fetchone()
    if n == 0:
        print("FAIL: 0 rows after filtering. Check the labels printed above and paste them to Claude.")
        return 1
    print(f"\nKept {n:,} sales from {lo} to {hi}")
    for row in con.execute("SELECT year(sale_date) y, property_type, count(*), round(median(price_per_sqm)) "
                           "FROM sales GROUP BY 1, 2 ORDER BY 1, 2").fetchall():
        print(f"  {row[0]} {row[1]:<6} {row[2]:>8,} sales  median {row[3]:,.0f} AED/sqm")

    con.execute(f"COPY sales TO '{OUT.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    print(f"\nOK: wrote {OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
