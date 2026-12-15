# Dubai Property Market Dashboard

Interactive dashboard of Dubai residential property sales, with an "Ask the data" assistant that turns plain-English questions into SQL. Work in progress (target: 1 Feb 2027).

## Problem
_To be written._

## Data
Dubai Land Department (DLD) open data, Transactions: https://dubailand.gov.ae/en/open-data/real-estate-data
Source: Dubai Land Department. Raw files are not stored in this repo.

### Get the data
1. Open https://dubailand.gov.ae/en/open-data/real-estate-data (Transactions tab).
2. Set Transaction Type = Sales, Usage = Residential, pick a date range, solve the captcha, click Search, then Download as CSV.
3. Save each file into `data/raw/` (any file name ending in `.csv`).
4. Run `python check_data.py`.

## Approach
_To be written._

## Results
_To be written._

## Tools
Python, pandas, DuckDB (SQL), Plotly, Streamlit, Groq API.

## Author
Ammar Zuhair · https://ammarzuhairbatah.github.io
