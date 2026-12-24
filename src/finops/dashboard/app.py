"""my-finops dashboard: income, spending and pipeline health, read-only.

    pip install -e ".[dashboard]"
    streamlit run src/finops/dashboard/app.py

It reads the same SUPABASE_DB_* values as the pipeline (from .env). Data is
cached for 60 seconds, so with the push service running a new transaction
shows up within about a minute without reloading anything by hand.

Keep it on your own machine: it shows your real money. Don't deploy it to a
public host without putting a sign-in in front of it.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from finops.config import DbSettings
from finops.dashboard import queries as q

REFRESH_SECONDS = 60

st.set_page_config(page_title="my-finops", layout="wide")


@st.cache_resource
def _conn():
    return q.open_readonly(DbSettings.from_env().conninfo())


@st.cache_data(ttl=REFRESH_SECONDS)
def load(name: str, *args) -> pd.DataFrame:
    """Run one query from queries.py and return a DataFrame (cached briefly)."""
    rows = getattr(q, name)(_conn(), *args)
    return pd.DataFrame(rows if isinstance(rows, list) else [rows])


def rupiah(x) -> str:
    return "–" if x is None or pd.isna(x) else f"Rp {float(x):,.0f}".replace(",", ".")


cashflow = load("monthly_cashflow")
st.title("my-finops")

if cashflow.empty:
    st.info("No transactions yet. Run the pipeline (or scripts/load_demo_data.py) and dbt build.")
    st.stop()

months = [m for m in reversed(cashflow["txn_month"].tolist())]
month: date = st.sidebar.selectbox("Month", months, format_func=lambda m: m.strftime("%B %Y"))
st.sidebar.caption(f"Refreshes every {REFRESH_SECONDS} seconds.")

# -- headline numbers for the chosen month ----------------------------------
row = cashflow.set_index("txn_month").loc[month]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Income", rupiah(row["income"]))
c2.metric("Spending", rupiah(row["expense"]))
c3.metric("Net", rupiah(row["net"]))
c4.metric("Kept", "–" if pd.isna(row["savings_rate"]) else f"{float(row['savings_rate']):.0%}")

# -- trend and breakdown ------------------------------------------------------
left, right = st.columns(2)
with left:
    st.subheader("Income vs spending by month")
    trend = cashflow.assign(month=cashflow["txn_month"].map(lambda m: m.strftime("%Y-%m")))
    st.bar_chart(trend.set_index("month")[["income", "expense"]].astype(float), stack=False)
with right:
    st.subheader(f"Where the money went, {month:%B}")
    spend = load("spend_by_category", month)
    if spend.empty:
        st.write("No spending this month.")
    else:
        st.bar_chart(spend.set_index("category")["amount"].astype(float), horizontal=True)

# -- transactions ------------------------------------------------------------
st.subheader("Transactions")
txns = load("transactions", month)
st.dataframe(
    txns[["txn_date", "account", "flow_kind", "category", "counterparty", "signed_amount"]],
    hide_index=True,
    width="stretch",
    column_config={"signed_amount": st.column_config.NumberColumn("amount", format="%,.0f")},
)

# -- the two things that need attention ----------------------------------------
todo, health_col = st.columns(2)
with todo:
    st.subheader("Needs a category")
    unc = load("uncategorized")
    if unc.empty:
        st.write("Everything is categorised.")
    else:
        st.caption("Add a rule in dbt/seeds/category_rules.csv or a manual category.")
        st.dataframe(unc, hide_index=True, width="stretch")
    pairs = load("possible_own_transfers")
    if not pairs.empty:
        st.subheader("Possible transfers between your accounts")
        st.caption("Same amount out of one account and into another within a day, counted "
                   "as spending and income. If it was your own money moving, set the "
                   "category to 'Own account transfer'.")  # fmt: skip
        st.dataframe(pairs, hide_index=True, width="stretch")
with health_col:
    st.subheader("Pipeline health")
    h = load("pipeline_health").iloc[0]
    st.write(f"Newest transaction: **{h['latest_txn_date'] or '–'}**")
    if h["last_run_at"] is not None and not pd.isna(h["last_run_at"]):
        local = pd.Timestamp(h["last_run_at"]).tz_convert("Asia/Jakarta")
        st.write(f"Last sync: **{local:%d %b %H:%M}** WIB, {h['last_run_status']}")
    if h["failed_emails"]:
        st.error(f"{h['failed_emails']} bank emails failed to parse. See README, 'finops reparse'.")
    else:
        st.success("No parse failures.")
