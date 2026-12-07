"""Response / order-channel view (supporting metrics 4-6)."""
import pandas as pd
import streamlit as st

import metrics


def render(df_context: pd.DataFrame) -> None:
    st.subheader("Response & order channels")
    st.caption("‘Unknown’ is a source channel bucket and is kept as-is. "
               "Channel mix % = channel net orders / total net orders. "
               "Response rate per 1,000 = net orders / mailed × 1,000. "
               "Refund rate = refund orders / gross orders.")
    data = metrics.channel_performance(df_context)

    c1, c2 = st.columns(2)
    with c1:
        rows = pd.DataFrame(data["channels"]).rename(columns={
            "channel": "Channel", "net_orders": "Net orders",
            "mix_pct": "Mix %", "orders_per_1000_mailed": "Orders per 1,000 mailed"})
        st.dataframe(rows.style.format({
            "Net orders": "{:,.0f}", "Mix %": "{:,.1f}%",
            "Orders per 1,000 mailed": "{:,.2f}"}),
            width="stretch", hide_index=True)
    with c2:
        st.bar_chart(pd.DataFrame(data["channels"]).set_index("channel")["mix_pct"],
                     width="stretch", height=240)

    c3, c4, c5 = st.columns(3)
    c3.metric("Response rate per 1,000 mailed",
              f"{data['response_rate_per_1000']:,.2f}"
              if data["response_rate_per_1000"] is not None else "n/a")
    c4.metric("Refund rate",
              f"{data['refund_rate']:,.1f}%" if data["refund_rate"] is not None else "n/a")
    c5.metric("Gross / net orders",
              f"{data['gross_orders']:,.0f} / {data['net_orders']:,.0f}")
