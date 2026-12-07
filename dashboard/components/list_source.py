"""List-source performance breakdown."""
import pandas as pd
import streamlit as st

import metrics


def render(df_context: pd.DataFrame) -> None:
    st.subheader("List source performance")
    tbl = metrics.list_source_performance(df_context)
    if tbl.empty:
        st.info("No rows in the current filter context.")
        return
    show = tbl.rename(columns={
        "list_source": "List source", "mailed": "Volume mailed",
        "net_pl": "Net P/L (actual)", "net_pl_per_1000": "Net P/L per 1,000",
        "net_orders": "Net orders", "rows": "Source rows"})
    st.dataframe(show.style.format({
        "Volume mailed": "{:,.0f}",
        "Net P/L (actual)": "{:,.2f}",
        "Net P/L per 1,000": "{:,.2f}",
        "Net orders": "{:,.0f}"}),
        width="stretch", hide_index=True)
    st.caption("‘External’ refers to the exact source label **External**.")
    st.bar_chart(tbl.set_index("list_source")["net_pl_per_1000"],
                 width="stretch", height=220)
