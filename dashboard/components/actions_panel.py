"""Recommended actions panel — two deterministic, rule-based action cards.

No LLM is involved in selecting the actions: they come straight from
metrics.recommend_actions() so every number ties out to the segment tables.
"""
import pandas as pd
import streamlit as st

import metrics

_TITLES = {
    "scale": ("📈 Scale", "success"),
    "pause": ("⏸️ Pause", "error"),
    "evidence": ("🔬 Gather more evidence", "warning"),
}


def render(df_focus: pd.DataFrame, month_a: str, month_b: str,
           df_context: pd.DataFrame) -> None:
    st.subheader("Recommended actions")
    st.caption(f"Focus month: **{month_a}** (context: **{month_b}** comparison, same "
               f"filters). Deterministic rules — see docs/METRICS.md §4. Each action "
               f"shows the rate **and** its mailing volume.")

    result = metrics.recommend_actions(
        df_focus,
        context_note=f"Focus month {month_a}; compared with {month_b}.")
    if result["note"]:
        st.info(result["note"])
    if not result["actions"]:
        return

    cols = st.columns(len(result["actions"]))
    for col, action in zip(cols, result["actions"]):
        title, tone = _TITLES.get(action["type"], (action["type"], "info"))
        with col:
            with st.container(border=True):
                st.markdown(f"### {title}")
                st.markdown(f"**{action['segment']}**")
                a, b = st.columns(2)
                a.metric("Net P/L per 1,000 mailed", f"{action['net_pl_per_1000']:,.2f}",
                         help="The rate (in source units).")
                b.metric("Mailing volume", f"{action['mailed']:,.0f}",
                         help="The volume the rate was computed on.")
                sign = "+" if action["impact"] >= 0 else ""
                if action["type"] == "pause":
                    label = "Avoidable loss"
                elif action["type"] == "evidence":
                    label = "P/L so far (below threshold)"
                else:
                    label = "P/L impact"
                st.markdown(f"**{label}:** {sign}{action['impact']:,.2f} "
                            f"(rate × volume ÷ 1,000)")

                # context vs the comparison month
                prior = df_context[df_context["month"] == month_b]
                prior_seg = prior[prior["segment_clean"] == action["segment"]]
                if not prior_seg.empty:
                    pr = metrics.kpis(prior_seg)
                    if pr["net_pl_per_1000"] is not None:
                        st.caption(f"In {month_b} the same segment ran at "
                                   f"**{pr['net_pl_per_1000']:,.2f}** per 1,000 "
                                   f"on {pr['mailed']:,.0f} mailed.")
                    else:
                        st.caption(f"Not present in {month_b} under these filters.")
                else:
                    st.caption(f"Not present in {month_b} under these filters.")

                st.caption(f"_Evidence: {action['evidence']}_")
