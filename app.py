"""Dubai Property Market Dashboard (Streamlit).

Run:  streamlit run app.py
Reads data/sales.parquet (built by build_data.py) with DuckDB.
"""
from pathlib import Path

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

import ask

DATA = Path(__file__).parent / "data" / "sales.parquet"
COLORS = {"Flat": "#257de0", "Villa": "#f47230"}            # fixed per entity, never by rank
REG_COLORS = {"Off-Plan Properties": "#00b894", "Existing Properties": "#f2a600"}
ONE = "#257de0"                                              # single-series charts

st.set_page_config(page_title="Dubai Property Market", layout="wide")


@st.cache_resource
def connect():
    con = duckdb.connect()
    con.execute(f"CREATE VIEW sales AS SELECT * FROM read_parquet('{DATA.as_posix()}')")
    return con


@st.cache_data
def options():
    con = connect()
    years = con.execute("SELECT min(year(sale_date)), max(year(sale_date)) FROM sales").fetchone()
    areas = [r[0] for r in con.execute(
        "SELECT area FROM sales GROUP BY area ORDER BY count(*) DESC").fetchall()]
    last = con.execute("SELECT max(sale_date) FROM sales").fetchone()[0]
    return years, areas, last


@st.cache_data
def query(sql: str, params: tuple) -> pd.DataFrame:
    return connect().execute(sql, list(params)).df()


def style(fig, height=340):
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=8, b=8), legend_title_text="",
                      legend=dict(orientation="h", y=1.08, x=0), hovermode="x unified")
    fig.update_xaxes(showgrid=False, title=None)
    fig.update_yaxes(gridcolor="rgba(128,128,128,0.15)", title=None)
    return fig


if not DATA.exists():
    st.error("data/sales.parquet not found. Run `python build_data.py` first.")
    st.stop()

(y_min, y_max), all_areas, last_date = options()

st.title("Dubai Property Market")
st.caption(f"Residential sales (flats and villas) registered with Dubai Land Department, "
           f"{y_min} to {last_date:%d %b %Y}. Source: DLD via Dubai Data open data.")

# ---- Filters: one row above the charts --------------------------------------
f1, f2, f3, f4 = st.columns([2, 1.2, 1.6, 3])
years = f1.slider("Years", y_min, y_max, (y_min, y_max))
types = f2.multiselect("Property", ["Flat", "Villa"], default=["Flat", "Villa"])
regs = f3.multiselect("Registration", ["Off-Plan Properties", "Existing Properties"],
                      default=["Off-Plan Properties", "Existing Properties"],
                      format_func=lambda s: s.replace(" Properties", ""))
areas = f4.multiselect("Areas (empty = all Dubai)", all_areas, placeholder="All areas")

if not types or not regs:
    st.warning("Pick at least one property type and one registration type.")
    st.stop()

where = ["year(sale_date) BETWEEN ? AND ?",
         f"property_type IN ({','.join('?' * len(types))})",
         f"registration IN ({','.join('?' * len(regs))})"]
params = [years[0], years[1], *types, *regs]
if areas:
    where.append(f"area IN ({','.join('?' * len(areas))})")
    params += areas
W = " AND ".join(where)
P = tuple(params)

# ---- KPI tiles ---------------------------------------------------------------
k = query(f"""SELECT count(*) AS n, median(price_aed) AS med_price, median(price_per_sqm) AS med_sqm,
                     avg(CASE WHEN registration = 'Off-Plan Properties' THEN 1 ELSE 0 END) AS offplan,
                     sum(price_aed) AS total
              FROM sales WHERE {W}""", P).iloc[0]
if k.n == 0:
    st.info("No sales match these filters.")
    st.stop()
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Sales", f"{int(k.n):,}")
c2.metric("Total value", f"AED {k.total / 1e12:,.2f}T" if k.total >= 1e12 else f"AED {k.total / 1e9:,.1f}B")
c3.metric("Median price", f"AED {k.med_price / 1e6:,.2f}M")
c4.metric("Median price per sq m", f"AED {k.med_sqm/1000:,.1f}K")
c5.metric("Off-plan share", f"{k.offplan:.0%}")

# ---- Row 1: price trend + monthly volume -------------------------------------
left, right = st.columns(2)
with left:
    st.subheader("Median price per sq m, by month")
    st.caption(f"Latest month is partial (data to {last_date:%d %b %Y}).")
    df = query(f"""SELECT date_trunc('month', sale_date) AS month, property_type,
                          median(price_per_sqm) AS aed_per_sqm, count(*) AS sales
                   FROM sales WHERE {W} GROUP BY 1, 2 HAVING count(*) >= 20 ORDER BY 1""", P)
    fig = px.line(df, x="month", y="aed_per_sqm", color="property_type",
                  color_discrete_map=COLORS, custom_data=["sales"])
    fig.update_traces(line_width=2, hovertemplate="AED %{y:,.0f} per sq m<br>%{customdata[0]:,} sales")
    st.plotly_chart(style(fig), width="stretch")
with right:
    st.subheader("Sales per month")
    st.caption(f"Latest month is partial (data to {last_date:%d %b %Y}).")
    df = query(f"""SELECT date_trunc('month', sale_date) AS month, property_type, count(*) AS sales
                   FROM sales WHERE {W} GROUP BY 1, 2 ORDER BY 1""", P)
    fig = px.bar(df, x="month", y="sales", color="property_type", color_discrete_map=COLORS)
    fig.update_traces(marker_line_width=0, hovertemplate="%{y:,} sales")
    fig.update_layout(bargap=0.15)
    st.plotly_chart(style(fig), width="stretch")

# ---- Row 2: areas + off-plan share -------------------------------------------
left, right = st.columns(2)
with left:
    st.subheader("Busiest 15 areas")
    df = query(f"""SELECT area, count(*) AS sales, median(price_per_sqm) AS aed_per_sqm
                   FROM sales WHERE {W} GROUP BY 1 ORDER BY 2 DESC LIMIT 15""", P)
    fig = px.bar(df.sort_values("sales"), x="sales", y="area", orientation="h",
                 custom_data=["aed_per_sqm"], color_discrete_sequence=[ONE])
    fig.update_traces(marker_line_width=0,
                      hovertemplate="%{y}<br>%{x:,} sales<br>AED %{customdata[0]:,.0f} per sq m<extra></extra>")
    fig = style(fig, 460)
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(gridcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig, width="stretch")
with right:
    st.subheader("Off-plan vs ready, share of sales by year")
    df = query(f"""SELECT CAST(year(sale_date) AS VARCHAR) AS yr, registration, count(*) AS sales
                   FROM sales WHERE {W} GROUP BY 1, 2 ORDER BY 1""", P)
    df["share"] = df["sales"] / df.groupby("yr")["sales"].transform("sum")
    df["registration"] = df["registration"].str.replace(" Properties", "")
    fig = px.bar(df, x="yr", y="share", color="registration", text=df["share"].map("{:.0%}".format),
                 color_discrete_map={k.replace(" Properties", ""): v for k, v in REG_COLORS.items()},
                 custom_data=["sales"])
    fig.update_traces(marker_line_width=0, textposition="inside", textfont_color="#191919",
                      hovertemplate="%{y:.0%} of sales<br>%{customdata[0]:,} sales")
    fig = style(fig, 460)
    fig.update_yaxes(tickformat=".0%", range=[0, 1])
    st.plotly_chart(fig, width="stretch")

# ---- Row 3: flats by bedrooms -------------------------------------------------
st.subheader("What a flat costs, by bedrooms")
df = query(f"""SELECT rooms, count(*) AS sales, median(price_aed) / 1e6 AS price_m, median(size_sqm) AS size_sqm
               FROM sales WHERE {W} AND property_type = 'Flat' AND rooms IS NOT NULL
               GROUP BY 1 HAVING count(*) >= 50 ORDER BY price_m""", P)
if df.empty:
    st.caption("No flats in this selection.")
else:
    fig = px.bar(df, x="rooms", y="price_m", custom_data=["sales", "size_sqm"],
                 text=df["price_m"].map("AED {:,.2f}M".format), color_discrete_sequence=[ONE])
    fig.update_traces(marker_line_width=0, textposition="outside", cliponaxis=False,
                      hovertemplate="%{x}<br>Median AED %{y:,.2f}M<br>Median %{customdata[1]:,.0f} sq m"
                                    "<br>%{customdata[0]:,} sales<extra></extra>")
    fig = style(fig)
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(ticksuffix="M")
    st.plotly_chart(fig, width="stretch")

with st.expander("Show the numbers (table view)"):
    st.dataframe(query(f"""SELECT year(sale_date) AS year, property_type, registration, count(*) AS sales,
                                  round(median(price_aed)) AS median_price_aed,
                                  round(median(price_per_sqm)) AS median_aed_per_sqm
                           FROM sales WHERE {W} GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""", P),
                 width="stretch", hide_index=True)

# ---- Ask the data --------------------------------------------------------------
st.divider()
st.subheader("Ask the data")
st.caption("Ask a question in plain English. An AI model (Groq) writes the SQL, the app checks it is read-only "
           "and runs it on all 2023+ sales. The filters above do not apply here. Always check the SQL.")


@st.cache_resource
def ask_connection():
    return ask.safe_connection(DATA)


MAX_QUESTIONS = 10  # per visitor session, protects the free Groq quota

client = ask.get_client()
if client is None:
    st.info("Ask the data needs a free Groq API key: create one at https://console.groq.com/keys, "
            "then put GROQ_API_KEY in .env (local) or in the app's Secrets (Streamlit Cloud) and restart.")
else:
    examples = ["Which 5 areas had the highest median price per sq m for flats in 2025?",
                "How did the median 2 bedroom flat price in Marsa Dubai change each year?",
                "What share of villa sales were off-plan each year?"]
    ex_cols = st.columns(len(examples))
    for col, ex in zip(ex_cols, examples):
        if col.button(ex, width="stretch"):
            st.session_state["question"] = ex
    with st.form("ask"):
        question = st.text_input("Your question", key="question",
                                 placeholder="e.g. What is the median price of a studio in Business Bay?")
        submitted = st.form_submit_button("Ask")
    asked = st.session_state.setdefault("asked", 0)
    if submitted and question.strip() and asked >= MAX_QUESTIONS:
        st.info(f"You've asked {MAX_QUESTIONS} questions, the limit for one visit (it keeps the free AI quota "
                "available for everyone). Please come back later to ask more.")
    elif submitted and question.strip():
        st.session_state["asked"] = asked + 1
        with st.spinner("Writing and running the query…"):
            try:
                a = ask.ask(question.strip(), ask_connection(), client)
            except ask.UnsafeSQL as e:
                st.error(f"Blocked: the generated query was not a safe read-only query ({e}). Try rephrasing.")
            except Exception as e:  # noqa: BLE001  (network, quota or SQL errors)
                st.error(ask.friendly_error(e))
            else:
                st.markdown(a.summary)
                st.dataframe(a.data, width="stretch", hide_index=True)
                with st.expander("SQL used"):
                    st.code(a.sql, language="sql")

st.caption("Data: Dubai Land Department via Dubai Data, under the Dubai Open Data Licence. "
           "Not affiliated with or endorsed by DLD or the Government of Dubai.")
st.caption("Built by Ammar Zuhair · Python, DuckDB, Plotly, Streamlit · "
           "[Source code](https://github.com/AmmarZuhairBatah/dubai-property-dashboard)")
