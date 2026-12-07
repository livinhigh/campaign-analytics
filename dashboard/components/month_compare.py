"""Month comparison: 5-month trend of the three core metrics."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import metrics


def render(df_context: pd.DataFrame, month_a: str, month_b: str) -> None:
    st.subheader("Month comparison")
    mk = metrics.month_kpis(df_context)
    if mk.empty:
        st.info("No rows in the current filter context.")
        return

    fig = go.Figure()
    fig.add_trace(go.Bar(x=mk["month"], y=mk["mailed"], name="Volume mailed",
                         yaxis="y1", opacity=0.55))
    fig.add_trace(go.Scatter(x=mk["month"], y=mk["net_pl"], name="Net P/L",
                             yaxis="y2", mode="lines+markers"))
    fig.add_trace(go.Scatter(x=mk["month"], y=mk["net_pl_per_1000"],
                             name="Net P/L per 1,000", yaxis="y3",
                             mode="lines+markers"))
    fig.update_layout(
        height=340, margin=dict(l=10, r=10, t=30, b=10),
        legend=dict(orientation="h", y=1.12),
        yaxis=dict(title="mailed", side="left"),
        yaxis2=dict(title="net P/L", overlaying="y", side="right", showgrid=False),
        yaxis3=dict(title="per 1,000", overlaying="y", side="right",
                    position=0.95, showgrid=False),
    )
    st.plotly_chart(fig, width="stretch")

    st.caption("Underlying values (all months in the current filter context):")
    show = mk.rename(columns={
        "month": "Month", "mailed": "Volume mailed", "net_pl": "Net P/L (actual)",
        "net_pl_per_1000": "Net P/L per 1,000", "rows": "Source rows"})
    st.dataframe(show.style.format({
        "Volume mailed": "{:,.0f}",
        "Net P/L (actual)": "{:,.2f}",
        "Net P/L per 1,000": "{:,.2f}"}),
        width="stretch", hide_index=True)
    st.caption(f"Rankings and KPI row above compare **{month_a}** vs **{month_b}**.")
