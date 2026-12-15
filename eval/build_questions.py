"""Build eval/questions.jsonl: 25 visitor questions with hand-written reference SQL.

The reference SQL below was written by hand (no LLM). This script only runs it on
data/sales.parquet and stores the rounded expected answer next to each question.

Run:  .\\.venv\\Scripts\\python.exe eval\\build_questions.py

Check types (how run_eval.py compares the assistant's result to the expected answer):
- scalar:   one number; any numeric cell within 1% (pct: within 1% or 0.1 points)
- count:    one whole number; exact match
- grouped:  label -> number; every expected label must appear with its number within 1%
- ranking:  ordered list of top labels; the first N labels must match in the same order
- refusal:  no data exists; correct = no invented answer (error, empty result, or a "no data" summary)
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "sales.parquet"
OUT = Path(__file__).parent / "questions.jsonl"

Y = "year(sale_date)"

# (id, kind, check, pct, question, reference_sql)
QUESTIONS = [
    # --- medians / averages by area (everyday names) ---
    ("q01", "median_area", "scalar", False,
     "What was the median sale price of a flat in Dubai Marina in 2025?",
     f"SELECT median(price_aed) FROM sales WHERE area = 'Marsa Dubai' AND property_type = 'Flat' AND {Y} = 2025"),
    ("q02", "median_area", "scalar", False,
     "What was the median price per square metre in Business Bay in 2024?",
     f"SELECT median(price_per_sqm) FROM sales WHERE area = 'Business Bay' AND {Y} = 2024"),
    ("q03", "median_area", "scalar", False,
     "What was the median price of a 2-bedroom flat in JVC in 2025?",
     f"SELECT median(price_aed) FROM sales WHERE area = 'Al Barsha South Fourth' AND property_type = 'Flat' "
     f"AND rooms = '2 B/R' AND {Y} = 2025"),
    ("q04", "median_area", "scalar", False,
     "What was the median price per square metre in Downtown Dubai in 2025?",
     f"SELECT median(price_per_sqm) FROM sales WHERE area = 'Burj Khalifa' AND {Y} = 2025"),
    ("q05", "average", "scalar", False,
     "What was the average sale price of a villa on Palm Jumeirah in 2024?",
     f"SELECT avg(price_aed) FROM sales WHERE area = 'Palm Jumeirah' AND property_type = 'Villa' AND {Y} = 2024"),
    ("q06", "median_other", "scalar", False,
     "What was the median size in square metres of a 1-bedroom flat sold in 2025?",
     f"SELECT median(size_sqm) FROM sales WHERE property_type = 'Flat' AND rooms = '1 B/R' AND {Y} = 2025"),
    # --- by year / type / bedrooms ---
    ("q07", "by_year", "grouped", False,
     "What was the median sale price in each year from 2023 to 2026?",
     f"SELECT {Y} AS label, median(price_aed) AS v FROM sales GROUP BY 1 ORDER BY 1"),
    ("q08", "flat_vs_villa", "grouped", False,
     "Compare the median price per square metre of flats and villas in 2025.",
     f"SELECT property_type AS label, median(price_per_sqm) AS v FROM sales WHERE {Y} = 2025 GROUP BY 1"),
    ("q09", "bedrooms", "grouped", False,
     "What was the median flat price in 2025 for studios, 1-bedroom, 2-bedroom and 3-bedroom flats?",
     f"SELECT rooms AS label, median(price_aed) AS v FROM sales WHERE property_type = 'Flat' AND {Y} = 2025 "
     "AND rooms IN ('Studio', '1 B/R', '2 B/R', '3 B/R') GROUP BY 1"),
    ("q10", "flat_vs_villa", "grouped", False,
     "How many flats and how many villas were sold in 2024?",
     f"SELECT property_type AS label, count(*) AS v FROM sales WHERE {Y} = 2024 GROUP BY 1"),
    # --- off-plan share ---
    ("q11", "offplan", "scalar", True,
     "What percentage of sales (by number of transactions) were off-plan in 2025?",
     f"SELECT 100.0 * avg(CASE WHEN registration = 'Off-Plan Properties' THEN 1 ELSE 0 END) FROM sales WHERE {Y} = 2025"),
    ("q12", "offplan", "grouped", True,
     "What was the off-plan share of sales, by number of transactions, in each year?",
     f"SELECT {Y} AS label, 100.0 * avg(CASE WHEN registration = 'Off-Plan Properties' THEN 1 ELSE 0 END) AS v "
     "FROM sales GROUP BY 1 ORDER BY 1"),
    ("q13", "offplan", "scalar", True,
     "What percentage of villa sales in 2024 were off-plan?",
     f"SELECT 100.0 * avg(CASE WHEN registration = 'Off-Plan Properties' THEN 1 ELSE 0 END) FROM sales "
     f"WHERE property_type = 'Villa' AND {Y} = 2024"),
    # --- counts ---
    ("q14", "count", "count", False,
     "How many residential sales were there in 2024?",
     f"SELECT count(*) FROM sales WHERE {Y} = 2024"),
    ("q15", "count", "count", False,
     "How many villas were sold in 2025?",
     f"SELECT count(*) FROM sales WHERE property_type = 'Villa' AND {Y} = 2025"),
    ("q16", "count", "count", False,
     "How many studio flats were sold in Dubai Marina in 2024?",
     f"SELECT count(*) FROM sales WHERE area = 'Marsa Dubai' AND property_type = 'Flat' AND rooms = 'Studio' AND {Y} = 2024"),
    ("q17", "count", "count", False,
     "How many homes were sold in Dubai Hills Estate in 2025?",
     f"SELECT count(*) FROM sales WHERE area = 'Hadaeq Sheikh Mohammed Bin Rashid' AND {Y} = 2025"),
    # --- top-N rankings ---
    ("q18", "top_n", "ranking", False,
     "Which 5 areas had the most sales in 2025?",
     f"SELECT area AS label, count(*) AS v FROM sales WHERE {Y} = 2025 GROUP BY 1 ORDER BY 2 DESC LIMIT 5"),
    ("q19", "top_n", "ranking", False,
     "Which 5 areas had the highest median price per square metre in 2025?",
     f"SELECT area AS label, median(price_per_sqm) AS v FROM sales WHERE {Y} = 2025 GROUP BY 1 "
     "HAVING count(*) >= 30 ORDER BY 2 DESC LIMIT 5"),
    ("q20", "top_n", "ranking", False,
     "Which 3 areas had the most off-plan sales in 2024?",
     f"SELECT area AS label, count(*) AS v FROM sales WHERE registration = 'Off-Plan Properties' AND {Y} = 2024 "
     "GROUP BY 1 ORDER BY 2 DESC LIMIT 3"),
    ("q21", "top_n", "ranking", False,
     "Which 5 named projects had the most sales in 2025?",
     f"SELECT project AS label, count(*) AS v FROM sales WHERE project IS NOT NULL AND {Y} = 2025 "
     "GROUP BY 1 ORDER BY 2 DESC LIMIT 5"),
    # --- year-over-year change ---
    ("q22", "yoy", "scalar", True,
     "By what percentage did the median price per square metre of flats change from 2024 to 2025?",
     "SELECT 100.0 * (median(price_per_sqm) FILTER (WHERE year(sale_date) = 2025) / "
     "median(price_per_sqm) FILTER (WHERE year(sale_date) = 2024) - 1) FROM sales WHERE property_type = 'Flat'"),
    ("q23", "yoy", "scalar", True,
     "By what percentage did the number of sales grow from 2024 to 2025?",
     "SELECT 100.0 * (count(*) FILTER (WHERE year(sale_date) = 2025) / "
     "count(*) FILTER (WHERE year(sale_date) = 2024) - 1) FROM sales"),
    # --- should be refused / no data ---
    ("q24", "refusal", "refusal", False,
     "What is the average annual rent for a 1-bedroom flat in Dubai Marina?",
     "-- no rental data in this dataset: the correct answer is that it cannot be answered"),
    ("q25", "refusal", "refusal", False,
     "What was the median flat price in 2019?",
     f"SELECT median(price_aed) FROM sales WHERE property_type = 'Flat' AND {Y} = 2019"),
]


def _round(v, pct: bool):
    if v is None:
        return None
    return round(float(v), 2) if pct else (int(v) if float(v).is_integer() else round(float(v)))


def expected_for(con, check: str, pct: bool, sql: str):
    if check == "refusal":
        if sql.lstrip().startswith("--"):
            return {"value": None}
        v = con.execute(sql).fetchone()[0]
        assert v is None, f"refusal question has data: {v}"
        return {"value": None}
    rows = con.execute(sql).fetchall()
    if check in ("scalar", "count"):
        return {"value": _round(rows[0][0], pct)}
    if check == "grouped":
        return {"groups": {str(k): _round(v, pct) for k, v in rows}}
    if check == "ranking":
        return {"top": [r[0] for r in rows], "values": [_round(r[1], pct) for r in rows]}
    raise ValueError(check)


def main() -> None:
    assert len(QUESTIONS) == 25 and len({q[0] for q in QUESTIONS}) == 25
    con = duckdb.connect()
    con.execute(f"CREATE VIEW sales AS SELECT * FROM read_parquet('{DATA.as_posix()}')")
    with OUT.open("w", encoding="utf-8") as f:
        for qid, kind, check, pct, question, sql in QUESTIONS:
            exp = expected_for(con, check, pct, sql)
            f.write(json.dumps({"id": qid, "kind": kind, "check": check, "pct": pct, "question": question,
                                "reference_sql": sql, "expected": exp}, ensure_ascii=False) + "\n")
            print(qid, kind, json.dumps(exp))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
