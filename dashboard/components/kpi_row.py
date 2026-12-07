"""Headline KPI row: the three mandated metrics for month A with delta vs month B."""
import streamlit as st


def _fmt_money(v):
    return f"{v:,.2f}" if v is not None else "n/a"


def _fmt_rate(v):
    return f"{v:,.2f}" if v is not None else "n/a"


def render(mom: dict) -> None:
    """mom = metrics.month_over_month(...) output."""
    a, b, delta = mom["a"], mom["b"], mom["delta"]
    st.caption(f"Headline metrics — **{mom['month_a']}** compared with **{mom['month_b']}** "
               f"(money in source units)")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Volume mailed",
                  f"{a['mailed']:,.0f}",
                  delta=(f"{delta['mailed']:+,.0f}" if delta["mailed"] is not None else None),
                  help="SUM(mailed) over the filtered rows of the month.")
    with c2:
        st.metric("Actual Net P/L",
                  _fmt_money(a["net_pl"]),
                  delta=(f"{delta['net_pl']:+,.2f}" if delta["net_pl"] is not None else None),
                  help="SUM(net_pl) — reported ACTUAL P/L (predicted_pl is never used here).")
    with c3:
        st.metric("Net P/L per 1,000 mailed",
                  _fmt_rate(a["net_pl_per_1000"]),
                  delta=(f"{delta['net_pl_per_1000']:+,.2f}"
                         if delta["net_pl_per_1000"] is not None else None),
                  help="SUM(net_pl) / SUM(mailed) * 1000 — ratio of sums, not an average of rates.")
    st.caption(f"Deltas are {mom['month_a']} minus {mom['month_b']} "
               f"({mom['month_b']}: mailed {b['mailed']:,.0f} · "
               f"net P/L {_fmt_money(b['net_pl'])} · "
               f"per 1,000 {_fmt_rate(b['net_pl_per_1000'])})")
