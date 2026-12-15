"""Tests for ask.py: the SQL safety guard, the locked-down connection, and the ask() flow with a fake LLM.

Run:  python -m pytest -q
No Groq key or network needed.
"""
from pathlib import Path
import sys
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ask  # noqa: E402


# ---------- fixtures ----------
@pytest.fixture()
def con(tmp_path):
    df = pd.DataFrame({
        "transaction_id": ["a", "b", "c", "d"],
        "sale_date": pd.to_datetime(["2024-01-05", "2024-06-01", "2025-02-10", "2025-03-01"]).date,
        "registration": ["Off-Plan Properties", "Existing Properties", "Off-Plan Properties", "Existing Properties"],
        "area": ["Marsa Dubai", "Business Bay", "Marsa Dubai", "Business Bay"],
        "property_type": ["Flat", "Flat", "Villa", "Flat"],
        "rooms": ["1 B/R", "2 B/R", None, "Studio"],
        "size_sqm": [70.0, 110.0, 300.0, 40.0],
        "price_aed": [1_400_000.0, 2_200_000.0, 6_000_000.0, 800_000.0],
    })
    df["price_per_sqm"] = df["price_aed"] / df["size_sqm"]
    path = tmp_path / "sales.parquet"
    df.to_parquet(path)
    return ask.safe_connection(path)


class FakeClient:
    """Mimics groq.Groq().chat.completions.create and replays canned replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model, messages, **kwargs):
        self.calls.append(messages)
        self.kwargs = dict(model=model, **kwargs)
        content = self.replies.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


# ---------- check_sql ----------
@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM sales",
    "select area, median(price_aed) from sales group by 1;",
    "WITH t AS (SELECT * FROM sales) SELECT count(*) FROM t",
    "SELECT area FROM sales WHERE area ILIKE '%update%'",   # keyword inside a string literal is fine
    "-- top areas\nSELECT area FROM sales",
])
def test_check_sql_allows_read_only_selects(sql):
    assert ask.check_sql(sql).lower().lstrip().startswith(("select", "with"))


@pytest.mark.parametrize("sql", [
    "",
    "DROP TABLE sales",
    "DELETE FROM sales",
    "SELECT 1; DROP TABLE sales",
    "COPY sales TO 'out.csv'",
    "ATTACH 'other.db'",
    "SELECT * FROM read_csv('C:/Users/secret.csv')",
    "SELECT * FROM read_parquet('x.parquet')",
    "PRAGMA database_list",
    "SET enable_external_access = true",
    "INSTALL httpfs",
    "SELECT getenv('GROQ_API_KEY')",
    "SELECT 1 /* hide */; DELETE FROM sales",
])
def test_check_sql_blocks_unsafe(sql):
    with pytest.raises(ask.UnsafeSQL):
        ask.check_sql(sql)


def test_extract_sql_from_fenced_reply():
    reply = "Here you go:\n```sql\nSELECT count(*) FROM sales\n```\nHope that helps"
    assert ask.extract_sql(reply) == "SELECT count(*) FROM sales"
    assert ask.extract_sql("SELECT 1") == "SELECT 1"


# ---------- safe_connection / run_sql ----------
def test_run_sql_returns_rows(con):
    df = ask.run_sql(con, "SELECT property_type, count(*) AS n FROM sales GROUP BY 1 ORDER BY 1")
    assert df.to_dict("records") == [{"property_type": "Flat", "n": 3}, {"property_type": "Villa", "n": 1}]


def test_connection_cannot_read_files_even_if_guard_is_bypassed(con, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("x\n1\n")
    with pytest.raises(duckdb.Error):
        con.execute(f"SELECT * FROM read_csv('{secret.as_posix()}')").fetchall()


def test_connection_settings_are_locked(con):
    with pytest.raises(duckdb.Error):
        con.execute("SET enable_external_access = true")


def test_run_sql_caps_rows(con):
    df = ask.run_sql(con, "SELECT * FROM range(10000) t(i)")
    assert len(df) == ask.MAX_ROWS


# ---------- ask() with a fake LLM ----------
def test_ask_happy_path(con):
    client = FakeClient([
        "```sql\nSELECT area, count(*) AS sales FROM sales GROUP BY 1 ORDER BY 2 DESC, 1\n```",
        "Business Bay and Marsa Dubai each had 2 sales.",
    ])
    a = ask.ask("Which areas had the most sales?", con, client, model="test")
    assert list(a.data["area"]) == ["Business Bay", "Marsa Dubai"]
    assert a.summary.startswith("Business Bay")
    assert "Business Bay" in client.calls[1][1]["content"]  # summary is grounded on the real result


def test_ask_repairs_a_failing_query_once(con):
    client = FakeClient([
        "```sql\nSELECT no_such_column FROM sales\n```",
        "```sql\nSELECT count(*) AS n FROM sales\n```",
        "There were 4 sales.",
    ])
    a = ask.ask("How many sales?", con, client, model="test")
    assert int(a.data["n"][0]) == 4
    assert "failed with" in client.calls[1][-1]["content"]


def test_gpt_oss_gets_low_reasoning_and_token_cap(con, monkeypatch):
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    client = FakeClient(["```sql\nSELECT count(*) AS n FROM sales\n```", "4 sales."])
    ask.ask("How many sales?", con, client)  # default model
    assert ask.DEFAULT_MODEL == "openai/gpt-oss-120b"
    assert client.kwargs["model"] == ask.DEFAULT_MODEL
    assert client.kwargs["reasoning_effort"] == "low"
    assert client.kwargs["max_completion_tokens"] == 2000


def test_ask_retries_when_result_is_empty(con):
    client = FakeClient([
        "```sql\nSELECT median(price_aed) AS med FROM sales WHERE area ILIKE '%Marina%'\n```",  # all-NULL result
        "```sql\nSELECT median(price_aed) AS med FROM sales WHERE area = 'Marsa Dubai'\n```",
        "The median is AED 3,700,000.",
    ])
    a = ask.ask("Median price in Dubai Marina?", con, client, model="test")
    assert a.data["med"][0] == 3_700_000
    assert "no data" in client.calls[1][-1]["content"]


def test_prompt_lists_popular_area_names(con):
    client = FakeClient(["```sql\nSELECT 1 AS x\n```", "1."])
    ask.ask("anything", con, client, model="test")
    system = client.calls[0][0]["content"]
    assert "Dubai Marina -> 'Marsa Dubai'" in system and "Downtown Dubai -> 'Burj Khalifa'" in system


@pytest.mark.parametrize("err, expected", [
    (Exception("Rate limit reached for model ... on tokens per day (TPD): Limit 200000"), "quota for today"),
    (type("RateLimitError", (Exception,), {})("Rate limit reached ... tokens per minute"), "busy"),
    (type("APIConnectionError", (Exception,), {})("Connection error."), "Could not reach"),
    (type("AuthenticationError", (Exception,), {})("Error code: 401 - Invalid API Key"), "rejected the API key"),
    (duckdb.BinderException("Referenced column x not found"), "rephrasing"),
])
def test_friendly_error_messages(err, expected):
    msg = ask.friendly_error(err)
    assert expected in msg
    assert "Traceback" not in msg and "200000" not in msg


def test_ask_refuses_unsafe_sql(con):
    client = FakeClient(["```sql\nDROP TABLE sales\n```"])
    with pytest.raises(ask.UnsafeSQL):
        ask.ask("Delete everything", con, client, model="test")
    assert con.execute("SELECT count(*) FROM sales").fetchone()[0] == 4
