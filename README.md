# Dubai Property Market Dashboard

[![tests](https://github.com/AmmarZuhairBatah/dubai-property-dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/AmmarZuhairBatah/dubai-property-dashboard/actions/workflows/tests.yml)

Interactive dashboard of 573,088 Dubai residential sales (flats and villas, January 2023 to December 2026), with an "Ask the data" assistant that answers plain-English questions by writing read-only SQL.

Live demo: https://dubai-property-az.streamlit.app

## Problem
Dubai publishes every registered property sale, but the raw export is two files of about 560 MB each with 47 columns, Arabic and English labels and official area names that differ from the names people use (Dubai Marina is "Marsa Dubai"). This project turns that export into a clean dataset and a dashboard that answers practical questions: how prices per sq m are moving, which areas are busiest, how big off-plan sales are and what a flat of each size costs.

## Data
Source: Dubai Land Department, Real Estate Transactions, via Dubai Data: https://data.dubai/en/l/470061
Used under the Dubai Open Data Licence. `data/sales.parquet` is adapted from it and is shared under the same licence. This project is not affiliated with or endorsed by Dubai Land Department or the Government of Dubai.

Cleaning (`build_data.py`):
- Kept sales (not mortgages or gifts) of residential flats and villas from 1 January 2023.
- Villas are matched on property type or sub-type, because many villa rows have no sub-type.
- Dropped rows with no price or size, and prices below AED 1,000 or above AED 200,000 per sq m (780 rows, 0.14%, treated as entry errors).
- Removed duplicate transaction IDs.
- 2026 is a partial year: the data runs to 11 December 2026.

Raw files are not stored in this repo. To rebuild, download the transactions CSVs from the link above into `data/raw/`.

## Approach
1. `check_data.py` checks the raw CSVs (row counts, date range, matching columns) using DuckDB, so 1 GB of CSV is read without loading it into memory.
2. `build_data.py` filters and cleans the data into `data/sales.parquet` (14 MB).
3. `sql/business_questions.sql` answers 5 business questions; `run_questions.py` writes the tables to `results/business_questions.md`.
4. `app.py` is a Streamlit dashboard: filters for years, property type, off-plan or ready and area; headline figures; monthly price and volume trends; busiest areas; off-plan share; flat prices by bedrooms; a table view.
5. "Ask the data" (`ask.py`): an LLM on Groq (`openai/gpt-oss-120b`) turns a question into one SQL query, which is checked and run on the data, then summarised in 1 to 3 sentences from the result only.
   - Safety: a guard allows only a single read-only SELECT on the `sales` table, and the query runs on an in-memory copy with file and network access switched off and settings locked.
   - Popular names are mapped to official DLD area names (for example Dubai Marina to Marsa Dubai, Downtown to Burj Khalifa).
   - If a query fails or returns no data, the model gets one automatic retry with the reason.
   - Rankings need at least 30 sales per group, and each visitor can ask up to 10 questions per session.
   - 48 pytest tests cover the SQL guard, the locked connection, the retry logic, error messages and the evaluation's scoring rules, using a fake model (no API key needed).

## Results
From `results/business_questions.md`:
- Median price per sq m rose from AED 16,176 to AED 18,524 for flats (+14.5%) and from AED 11,329 to AED 15,792 for villas (+39.4%) between 2023 and 2025.
- Off-plan sales grew from 60.2% of sales in 2023 to 71.9% in 2025, and cost more per sq m than ready homes (AED 19,466 vs AED 14,616 in 2025).
- The busiest areas in 2025 were Al Barsha South Fourth (Jumeirah Village Circle, 9.9% of sales), Business Bay (6.5%) and Wadi Al Safa 5 (6.1%).
- In 2025 the median flat cost AED 0.71M for a studio, AED 1.25M for 1 bedroom and AED 2.3M for 2 bedrooms.

### Assistant evaluation
25 hand-written questions, each with reference SQL run on the data (`eval/questions.jsonl`), covering medians and averages by area, year, bedrooms, flat vs villa, off-plan share, counts, top-N rankings, year-over-year change, everyday area names and 2 questions the data cannot answer. `eval/run_eval.py` asks each one through the app's own `ask.ask()` and scores the result table (numbers within 1%, exact counts, top-N in order). Details: `eval/RESULTS.md` and `eval/results.csv`.
- Run 1 (all 25 questions): 23/25 correct.
- Run 2 (stopped by the Groq daily limit after 24 questions): 21/24 correct, 1.7 s and about 1,130 tokens per question on average.
- Answers vary between runs, even at temperature 0.

Known failures:
- q05: asked for an average, the query computed a median and the summary called it the average.
- q24: asked for rent, which is not in the data; it answered with the average sale price as "annual rent".
- q21 (run 2 only): a blank project name was ranked in a top 5 of projects.

Rerun (resumes from `eval/cache.jsonl`; delete it for a fresh run):
```powershell
cd C:\PROJECTS\dev\dubai-property-dashboard; .\.venv\Scripts\python.exe eval\run_eval.py; if ($LASTEXITCODE -eq 0) { "EVAL OK" } else { "EVAL FAILED" }
```

## Tools
Python, DuckDB (SQL), pandas, Plotly, Streamlit, Groq API, pytest.

## How to run locally
```powershell
git clone https://github.com/AmmarZuhairBatah/dubai-property-dashboard.git; cd dubai-property-dashboard; python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt; if ($LASTEXITCODE -eq 0) { "INSTALL OK" } else { "INSTALL FAILED" }
```
```powershell
.\.venv\Scripts\python.exe -m pytest -q; if ($LASTEXITCODE -eq 0) { "TESTS OK" } else { "TESTS FAILED" }
```
```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```
For "Ask the data", copy `.env.example` to `.env` and add a free Groq API key from https://console.groq.com/keys. The dashboard works without it.

## Author
Ammar Zuhair · https://ammarzuhairbatah.github.io
