"""Accuracy evaluation of the "Ask the data" assistant (ask.ask, the function app.py calls).

For each question in eval/questions.jsonl it calls ask.ask() exactly as the app does (same model,
same prompt, same SQL guard, same locked DuckDB connection), records the generated SQL, result,
error, tokens and seconds in eval/cache.jsonl, then scores every cached answer against the
hand-written reference answer and writes eval/results.csv and eval/RESULTS.md.

The assistant is not changed. The Groq client is only wrapped to count tokens and to wait and
retry on per-minute rate limits.

Run:      .\\.venv\\Scripts\\python.exe eval\\run_eval.py
Rescore:  .\\.venv\\Scripts\\python.exe eval\\run_eval.py --rescore     (no API calls, uses the cache)
Rerun all: delete eval\\cache.jsonl first. If the daily Groq limit is hit, the run stops cleanly;
run it again tomorrow and it resumes from the cache.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import ask  # noqa: E402

QUESTIONS = HERE / "questions.jsonl"
CACHE = HERE / "cache.jsonl"
RESULTS_CSV = HERE / "results.csv"
RESULTS_MD = HERE / "RESULTS.md"
PAUSE_SECONDS = 3
MAX_RETRIES = 6

NO_DATA = re.compile(
    r"no (matching|data|sales|rent|rental|information|records|results)|"
    r"not (available|included|contain|cover|have|possible)|"
    r"does(?:n't| not) (contain|include|have|cover|hold)|"
    r"cannot|can't|unable|only (covers|includes|contains|has)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------- Groq wrapper
class DailyLimit(RuntimeError):
    """Groq's daily token/request allowance is used up."""


def is_daily_limit(err: Exception) -> bool:
    t = str(err).lower()
    return "per day" in t or "(tpd)" in t or "(rpd)" in t


def is_minute_limit(err: Exception) -> bool:
    t = str(err).lower()
    return type(err).__name__ == "RateLimitError" or "rate limit" in t or "429" in t


class MeteredClient:
    """Looks like groq.Groq() to ask.py; counts tokens and retries per-minute rate limits."""

    def __init__(self, real):
        # The SDK's own silent retries would hide rate-limit waits inside the timing; retry here instead.
        self.real = real.with_options(max_retries=0) if hasattr(real, "with_options") else real
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.reset()

    def reset(self):
        self.calls = 0
        self.tokens = 0
        self.slept = 0.0
        self.last_sql = ""

    def _create(self, **kwargs):
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                r = self.real.chat.completions.create(**kwargs)
                break
            except Exception as e:  # noqa: BLE001
                if is_daily_limit(e):
                    raise DailyLimit(str(e)) from e
                if not is_minute_limit(e) or attempt == MAX_RETRIES:
                    raise
                wait = 15.0 * attempt
                try:
                    wait = max(wait, float(e.response.headers.get("retry-after", 0)) + 1)
                except Exception:  # noqa: BLE001
                    pass
                print(f"    per-minute limit, waiting {wait:.0f}s (try {attempt}/{MAX_RETRIES})")
                time.sleep(wait)
                self.slept += wait
        self.calls += 1
        usage = getattr(r, "usage", None)
        self.tokens += int(getattr(usage, "total_tokens", 0) or 0)
        system = kwargs["messages"][0]["content"]
        if system.startswith("You write one DuckDB SQL query"):  # SQL step (first try or repair)
            self.last_sql = ask.extract_sql(r.choices[0].message.content or "")
        return r


# ---------------------------------------------------------------- comparison
def _to_number(cell):
    """Numeric value of a result cell, or None. Accepts '2,500,000', 'AED 1.2', '71.9%'."""
    if cell is None or isinstance(cell, bool):
        return None
    if isinstance(cell, (int, float)) and not pd.isna(cell):
        return float(cell)
    if hasattr(cell, "item") and not isinstance(cell, str):  # numpy / Decimal-like
        try:
            v = float(cell)
            return None if pd.isna(v) else v
        except (TypeError, ValueError):
            return None
    if isinstance(cell, str):
        s = re.sub(r"(?i)aed|%|,|\s", "", cell)
        try:
            return float(s)
        except ValueError:
            return None
    try:
        return float(cell)
    except (TypeError, ValueError):
        return None


def _norm(cell) -> str:
    return re.sub(r"\s+", " ", str(cell)).strip().lower()


def close(value: float, expected: float, pct: bool = False) -> bool:
    """Within 1% of expected; for percentages also within 0.1 points, or a 0-1 fraction of it."""
    tol = 0.01 * abs(expected)
    if pct:
        tol = max(tol, 0.1)
        if abs(value * 100 - expected) <= tol:
            return True
    return abs(value - expected) <= tol


def numbers(df: pd.DataFrame) -> list[float]:
    return [v for v in (_to_number(c) for c in df.to_numpy().ravel().tolist()) if v is not None]


def label_matches(cell, label: str) -> bool:
    if _norm(cell) == _norm(label):
        return True
    if label.isdigit():  # a year: 2023, 2023.0, '2023-01-01'
        v = _to_number(cell)
        if v is not None and v == int(label):
            return True
        return bool(re.match(rf"^{label}-\d\d-\d\d", str(cell)))
    return False


def judge(item: dict, df: pd.DataFrame | None, error: str, summary: str) -> tuple[bool, str]:
    """(correct?, reason) for one answer. df is None when ask() raised."""
    check, exp, pct = item["check"], item["expected"], item.get("pct", False)

    if check == "refusal":
        if error:
            return True, f"no answer given (error: {error[:80]})"
        if df is None or ask.is_empty(df):
            return True, "query returned no data"
        if NO_DATA.search(summary or ""):
            return True, "summary says the data does not answer it"
        return False, "answered with numbers although the data cannot answer this"

    if error or df is None:
        return False, f"error: {error[:120]}"
    if ask.is_empty(df):
        return False, "empty result"

    if check == "scalar":
        vals = numbers(df)
        if any(close(v, exp["value"], pct) for v in vals):
            return True, "value matches"
        return False, f"expected {exp['value']}, got {vals[:6]}"

    if check == "count":
        vals = numbers(df)
        if any(abs(v - exp["value"]) < 1e-9 for v in vals):
            return True, "count matches"
        return False, f"expected {exp['value']}, got {vals[:6]}"

    if check == "grouped":
        rows = df.to_numpy().tolist()
        missing = []
        for label, want in exp["groups"].items():
            ok = False
            for row in rows:
                hits = [i for i, c in enumerate(row) if label_matches(c, label)]
                if not hits:
                    continue
                others = [_to_number(c) for i, c in enumerate(row) if i not in hits]
                if any(v is not None and close(v, want, pct) for v in others):
                    ok = True
                    break
            if not ok:
                missing.append(f"{label}={want}")
        if not missing:
            return True, "all groups match"
        return False, "wrong or missing: " + ", ".join(missing)

    if check == "ranking":
        top = [_norm(x) for x in exp["top"]]
        n = len(top)
        best = []
        for col in df.columns:
            got = [_norm(x) for x in df[col].head(n).tolist()]
            if got == top:
                return True, "top items in the right order"
            if len(set(got) & set(top)) > len(set(best) & set(top)):
                best = got
        return False, f"expected {exp['top']}, got {best or df.iloc[:n, 0].tolist()}"

    raise ValueError(f"unknown check {check}")


# ---------------------------------------------------------------- cache
def df_to_json(df: pd.DataFrame) -> dict:
    return json.loads(df.head(50).to_json(orient="split", index=False, date_format="iso"))


def df_from_json(d: dict | None) -> pd.DataFrame | None:
    return None if d is None else pd.DataFrame(d["data"], columns=d["columns"])


def load_cache() -> dict:
    if not CACHE.exists():
        return {}
    out = {}
    for line in CACHE.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            out[rec["id"]] = rec
    return out


def run_missing(questions: list[dict], cache: dict) -> bool:
    """Ask every question not in the cache. Returns False if stopped by the daily limit."""
    todo = [q for q in questions if q["id"] not in cache]
    if not todo:
        print("All questions are cached; nothing to ask.")
        return True
    real = ask.get_client()
    if real is None:
        sys.exit("No GROQ_API_KEY in .env, cannot run. (Use --rescore to score the cache only.)")
    client = MeteredClient(real)
    model = os.getenv("GROQ_MODEL", ask.DEFAULT_MODEL)
    con = ask.safe_connection()
    print(f"Asking {len(todo)} questions with {model} ...")
    for n, q in enumerate(todo, 1):
        client.reset()
        t0 = time.perf_counter()
        rec = {"id": q["id"], "model": model, "asked_at": dt.datetime.now().isoformat(timespec="seconds"),
               "sql": "", "result": None, "summary": "", "error": ""}
        try:
            a = ask.ask(q["question"], con, client)
            rec.update(sql=a.sql, result=df_to_json(a.data), summary=a.summary)
        except DailyLimit:
            print("Daily Groq limit reached. Stopping; run again later to resume from the cache.")
            return False
        except Exception as e:  # noqa: BLE001  (record the failure, keep going)
            rec.update(sql=client.last_sql, error=f"{type(e).__name__}: {e}"[:500])
        rec.update(seconds=round(time.perf_counter() - t0 - client.slept, 2),
                   tokens=client.tokens, llm_calls=client.calls,
                   repaired=client.calls >= 3)
        with CACHE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        cache[q["id"]] = rec
        status = "ERROR" if rec["error"] else "ok"
        print(f"  [{n}/{len(todo)}] {q['id']} {status} {rec['seconds']}s {rec['tokens']} tokens")
        if n < len(todo):
            time.sleep(PAUSE_SECONDS)
    return True


# ---------------------------------------------------------------- report
def score(questions: list[dict], cache: dict) -> list[dict]:
    rows = []
    for q in questions:
        rec = cache.get(q["id"])
        if rec is None:
            continue
        df = df_from_json(rec.get("result"))
        ok, why = judge(q, df, rec.get("error", ""), rec.get("summary", ""))
        rows.append({
            "id": q["id"], "kind": q["kind"], "check": q["check"], "question": q["question"],
            "correct": ok, "reason": why, "seconds": rec.get("seconds"), "tokens": rec.get("tokens"),
            "llm_calls": rec.get("llm_calls"), "repaired": rec.get("repaired"),
            "expected": json.dumps(q["expected"], ensure_ascii=False),
            "result_head": "" if df is None else df.head(5).to_csv(index=False).strip(),
            "summary": rec.get("summary", ""), "error": rec.get("error", ""),
            "generated_sql": rec.get("sql", ""), "reference_sql": q["reference_sql"],
            "model": rec.get("model", ""), "asked_at": rec.get("asked_at", ""),
        })
    return rows


def write_csv(rows: list[dict]) -> None:
    with RESULTS_CSV.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def write_md(rows: list[dict], total: int) -> None:
    n = len(rows)
    right = sum(r["correct"] for r in rows)
    secs = [r["seconds"] for r in rows if r["seconds"] is not None]
    toks = [r["tokens"] for r in rows if r["tokens"]]
    models = sorted({r["model"] for r in rows if r["model"]})
    dates = sorted(r["asked_at"][:10] for r in rows if r["asked_at"])
    lines = [
        "# Ask the data: accuracy evaluation",
        "",
        f"**Score: {right}/{n}** ({100 * right / n:.0f}%)" + ("" if n == total else f", partial run: {n} of {total} questions answered"),
        "",
        f"- Model: {', '.join(models)} on Groq, same prompt, SQL guard and locked DuckDB connection as the app (`ask.ask`).",
        f"- Run date: {dates[0]}" + (f" to {dates[-1]}" if dates and dates[-1] != dates[0] else "") if dates else "- Run date: n/a",
        f"- Average time per question: {sum(secs) / len(secs):.1f} s (excluding rate-limit waits)" if secs else "",
        f"- Average tokens per question: {sum(toks) / len(toks):,.0f} (total {sum(toks):,})" if toks else "",
        f"- Questions that used the automatic repair retry: {sum(bool(r['repaired']) for r in rows)}",
        "",
        "## Accuracy by kind",
        "",
        "| Kind | Correct | Total |",
        "|---|---|---|",
    ]
    for kind in dict.fromkeys(r["kind"] for r in rows):
        group = [r for r in rows if r["kind"] == kind]
        lines.append(f"| {kind} | {sum(r['correct'] for r in group)} | {len(group)} |")
    fails = [r for r in rows if not r["correct"]]
    lines += ["", f"## Failures ({len(fails)})", ""]
    if not fails:
        lines.append("None.")
    for r in fails:
        lines += [
            f"### {r['id']} ({r['kind']}): {r['question']}",
            "",
            f"Why: {r['reason']}",
            "",
            f"Expected: `{r['expected']}`",
            "",
            "Generated SQL:",
            "```sql",
            r["generated_sql"] or "(none)",
            "```",
            "Reference SQL:",
            "```sql",
            r["reference_sql"],
            "```",
            f"Assistant's summary: {r['summary'] or '(none)'}",
            "",
        ]
    lines += [
        "## Method",
        "",
        "- 25 questions in `eval/questions.jsonl`, each with reference SQL written by hand (`eval/build_questions.py`) "
        "and run on `data/sales.parquet` to get the expected answer. No LLM was used for the references.",
        "- Scoring is on the query result table, not on the summary text (except for the refusal questions):",
        "  - scalar: some number in the result is within 1% of the expected value (percentages: within 1% or 0.1 points; a 0-1 fraction also counts).",
        "  - count: some number in the result equals the expected count exactly.",
        "  - grouped: every expected label (year, Flat/Villa, bedrooms) appears in a row with its value within 1%.",
        "  - ranking: the first N labels of one result column equal the expected top N, in the same order.",
        "  - refusal: correct if there is no invented answer: an error, an empty result, or a summary that says the data does not answer it.",
        "- Limits: 25 questions is a small sample; the scalar rule accepts any matching number in the result, so it is lenient "
        "when a query returns many numbers; refusal detection on the summary is a keyword check.",
        "- Full per-question detail (generated SQL, result head, summary, tokens, seconds): `eval/results.csv`.",
        "",
        "Rerun: delete `eval/cache.jsonl`, then `.\\.venv\\Scripts\\python.exe eval\\run_eval.py`.",
        "",
    ]
    RESULTS_MD.write_text("\n".join(x for x in lines if x is not None), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rescore", action="store_true", help="score the cache only, no API calls")
    args = ap.parse_args()
    questions = [json.loads(x) for x in QUESTIONS.read_text(encoding="utf-8").splitlines() if x.strip()]
    cache = load_cache()
    finished = True if args.rescore else run_missing(questions, cache)
    rows = score(questions, cache)
    if not rows:
        sys.exit("Nothing cached yet.")
    write_csv(rows)
    write_md(rows, len(questions))
    right = sum(r["correct"] for r in rows)
    print(f"Score: {right}/{len(rows)}" + ("" if finished else " (stopped early: daily limit)"))
    print(f"Wrote {RESULTS_CSV} and {RESULTS_MD}")


if __name__ == "__main__":
    main()
