"""Ask the data: turn a plain-English question into SQL with Groq, check it, run it on DuckDB.

Safety comes from two layers:
1. check_sql() only lets through one read-only SELECT/WITH statement on the `sales` table.
2. safe_connection() loads the data into memory, then switches off file and network access
   and locks the settings, so even a query that slipped past check_sql cannot read or write files.

Needs GROQ_API_KEY in .env (free key: https://console.groq.com/keys). GROQ_MODEL is optional.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).parent
DATA = ROOT / "data" / "sales.parquet"
DEFAULT_MODEL = "openai/gpt-oss-120b"  # own daily allowance, separate from JobFit's gpt-oss-20b
MAX_ROWS = 500

SCHEMA = """Table `sales`: one row per residential sale in Dubai (Dubai Land Department), 2023-01-01 to {last}.
Columns:
- transaction_id VARCHAR
- sale_date DATE
- procedure VARCHAR (e.g. 'Sell', 'Sell - Pre registration')
- registration VARCHAR: 'Off-Plan Properties' or 'Existing Properties' (existing = ready homes)
- area VARCHAR: official DLD area name, NOT the marketing name. Popular names -> exact area value:
{aliases}
  Business Bay and Palm Jumeirah keep their names. For any other community, match it with
  master_project ILIKE '%name%' OR project ILIKE '%name%' instead of area.
- property_type VARCHAR: 'Flat' or 'Villa'
- rooms VARCHAR: 'Studio', '1 B/R', '2 B/R', '3 B/R', '4 B/R', '5 B/R', ... or NULL (mostly villas)
- size_sqm DOUBLE (square metres)
- price_aed DOUBLE (sale price in AED)
- price_per_sqm DOUBLE (AED per square metre)
- has_parking VARCHAR
- project, master_project, nearest_metro, nearest_mall, nearest_landmark VARCHAR (English names, may be NULL)
"""

SYSTEM = """You write one DuckDB SQL query that answers the user's question about Dubai property sales.
{schema}
Rules:
- Return ONLY the SQL inside a ```sql code block. One SELECT (or WITH ... SELECT) statement. No other text.
- Use only the table `sales`. Never use read_csv, read_parquet, COPY, ATTACH, PRAGMA, SET or any DDL/DML.
- Prefer median() for prices. Round money to whole AED and percentages to 1 decimal.
- For a popular name listed above, filter on the exact area value (area = '...'), never ILIKE on the popular name.
- When ranking areas or projects by a median or average, only include groups with at least 30 sales
  (HAVING count(*) >= 30) and return the sales count as a column.
- Give columns short readable aliases. Order results sensibly and LIMIT to 50 rows or fewer.
- The latest year is partial; say nothing about it in SQL, just query the data.
"""

# Marketing name -> official DLD area (checked against data/sales.parquet master_project values).
ALIASES = {
    "Dubai Marina": "Marsa Dubai",
    "Downtown Dubai": "Burj Khalifa",
    "Jumeirah Village Circle (JVC)": "Al Barsha South Fourth",
    "Jumeirah Village Triangle (JVT)": "Al Barsha South Fifth",
    "Dubai Hills Estate": "Hadaeq Sheikh Mohammed Bin Rashid",
    "Dubai Creek Harbour": "Al Khairan First",
    "DAMAC Hills": "Al Hebiah Third",
}

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|create|drop|alter|truncate|copy|attach|detach|install|load|pragma|set|reset|"
    r"call|export|import|checkpoint|vacuum|grant|revoke|use|read_csv|read_csv_auto|read_parquet|read_json|"
    r"read_json_auto|read_text|read_blob|parquet_scan|csv_scan|glob|getenv|httpfs|sniff_csv)\b",
    re.IGNORECASE,
)


class UnsafeSQL(ValueError):
    """The generated SQL is not a single read-only query on `sales`."""


@dataclass
class Answer:
    question: str
    sql: str
    data: pd.DataFrame
    summary: str


def extract_sql(text: str) -> str:
    """Pull the SQL out of a model reply (```sql fenced block, or the whole reply)."""
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else text).strip()


def check_sql(sql: str) -> str:
    """Return the cleaned SQL if it is one read-only SELECT/WITH query, else raise UnsafeSQL."""
    s = re.sub(r"--[^\n]*", " ", sql)          # strip line comments
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.DOTALL)  # strip block comments
    s = s.strip().rstrip(";").strip()
    if not s:
        raise UnsafeSQL("The model returned no SQL.")
    if ";" in s:
        raise UnsafeSQL("Only one SQL statement is allowed.")
    if not re.match(r"^(select|with)\b", s, re.IGNORECASE):
        raise UnsafeSQL("Only SELECT queries are allowed.")
    bad = FORBIDDEN.search(re.sub(r"'(?:[^']|'')*'", "''", s))  # ignore words inside string literals
    if bad:
        raise UnsafeSQL(f"'{bad.group(0)}' is not allowed.")
    return s


def safe_connection(parquet: Path = DATA) -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with the sales table loaded and file/network access switched off."""
    con = duckdb.connect()
    con.execute(f"CREATE TABLE sales AS SELECT * FROM read_parquet('{Path(parquet).as_posix()}')")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def run_sql(con: duckdb.DuckDBPyConnection, sql: str) -> pd.DataFrame:
    sql = check_sql(sql)
    return con.execute(f"SELECT * FROM ({sql}) AS q LIMIT {MAX_ROWS}").df()


def friendly_error(err: Exception) -> str:
    """Short message for visitors instead of a raw API or database error."""
    text = str(err).lower()
    name = type(err).__name__
    if "per day" in text or "tokens per day" in text or "requests per day" in text:
        return "The free AI quota for today is used up. Please try again tomorrow."
    if name == "RateLimitError" or "rate limit" in text or "429" in text:
        return "The AI service is busy right now. Please wait a minute and try again."
    if name in {"APIConnectionError", "APITimeoutError"} or "timed out" in text:
        return "Could not reach the AI service. Check the connection and try again."
    if name in {"AuthenticationError", "PermissionDeniedError"} or "401" in text or "invalid api key" in text:
        return "The AI service rejected the API key. The site owner needs to check GROQ_API_KEY."
    return "I couldn't answer that one. Try rephrasing the question."


def is_empty(df: pd.DataFrame) -> bool:
    """No rows, or only NULLs (e.g. median() over zero matching sales)."""
    return df.empty or bool(df.isna().all().all())


def get_client():
    """Groq client from GROQ_API_KEY in .env, or None if no key is set."""
    load_dotenv(ROOT / ".env")
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:  # Streamlit Community Cloud keeps it in st.secrets
        try:
            import streamlit as st
            key = str(st.secrets.get("GROQ_API_KEY", "")).strip()
        except Exception:  # noqa: BLE001  (no secrets file locally)
            key = ""
    if not key or key == "your_key_here":
        return None
    from groq import Groq
    return Groq(api_key=key)


def _chat(client, model: str, messages: list[dict]) -> str:
    kwargs = dict(model=model, messages=messages, temperature=0)
    if "gpt-oss" in model:  # reasoning model: keep its thinking short to save tokens
        kwargs.update(reasoning_effort="low", max_completion_tokens=2000)
    r = client.chat.completions.create(**kwargs)
    return r.choices[0].message.content or ""


def ask(question: str, con: duckdb.DuckDBPyConnection, client, model: str | None = None) -> Answer:
    """Question -> SQL -> checked -> run -> short summary.

    One automatic repair if the SQL fails, or if it returns no data (usually a wrong area name).
    """
    model = model or os.getenv("GROQ_MODEL", DEFAULT_MODEL)
    last = con.execute("SELECT max(sale_date) FROM sales").fetchone()[0]
    aliases = "\n".join(f"    {k} -> '{v}'" for k, v in ALIASES.items())
    messages = [{"role": "system", "content": SYSTEM.format(schema=SCHEMA.format(last=last, aliases=aliases))},
                {"role": "user", "content": question}]
    sql = extract_sql(_chat(client, model, messages))
    problem = ""
    try:
        df = run_sql(con, sql)
        if is_empty(df):
            problem = ("That query returned no data. Check the area name against the popular-name list, "
                       "or match master_project/project with ILIKE. Return a corrected query.")
    except UnsafeSQL:
        raise
    except duckdb.Error as e:
        problem = f"That query failed with: {e}\nReturn a corrected query."
    if problem:  # one repair attempt
        messages += [{"role": "assistant", "content": f"```sql\n{sql}\n```"},
                     {"role": "user", "content": problem}]
        sql = extract_sql(_chat(client, model, messages))
        df = run_sql(con, sql)

    preview = df.head(20).to_csv(index=False)
    summary = _chat(client, model, [
        {"role": "system", "content": "Answer the question in 1-3 plain sentences using ONLY the query result given. "
                                      "Quote the key numbers with units, written like AED 1,250,000 or "
                                      "AED 18,500 per sq m (comma thousands separators). Do not put numbers or names in quotes. "
                                      "If the result is empty or all blank, say no matching sales were found. "
                                      "Do not invent anything not in the result."},
        {"role": "user", "content": f"Question: {question}\n\nQuery result (CSV, first 20 rows):\n{preview}"},
    ]).strip()
    return Answer(question=question, sql=check_sql(sql), data=df, summary=summary)
