"""Segment rankings — the 10k-after-filters rule applied separately per month."""
import pandas as pd
import streamlit as st

import metrics
from config import MIN_MAILED_FOR_RANKING


def _table(df_month: pd.DataFrame, month: str) -> pd.DataFrame:
    seg = metrics.segment_rankings_for_month(df_month, month, MIN_MAILED_FOR_RANKING)
    qual = seg[seg["qualifies"]].copy()
    return qual.rename(columns={
        "segment": "Segment", "mailed": "Volume mailed", "net_pl": "Net P/L (actual)",
        "net_pl_per_1000": "Net P/L per 1,000", "net_orders": "Net orders"})


def render(df_context: pd.DataFrame, month_a: str, month_b: str) -> None:
    st.subheader("Segment rankings (named segments)")
    st.caption(f"Rule: named segments with **≥ {MIN_MAILED_FOR_RANKING:,} mailed after "
               f"filters**, applied separately to each compared month. "
               f"Rows without a catalog match stay in totals but unnamed segments "
               f"never enter these rankings.")

    col_a, col_b = st.columns(2)
    for col, month in ((col_a, month_a), (col_b, month_b)):
        with col:
            tbl = _table(df_context, month)
            st.markdown(f"**{month}** — {len(tbl)} qualifying segment(s)")
            if tbl.empty:
                st.info("No named segment reaches the threshold under these filters.")
            else:
                st.dataframe(tbl.style.format({
                    "Volume mailed": "{:,.0f}",
                    "Net P/L (actual)": "{:,.2f}",
                    "Net P/L per 1,000": "{:,.2f}",
                    "Net orders": "{:,.0f}"}),
                    width="stretch", hide_index=True, height=320)
