"""Decision dashboard + AI assistant — one screen for the marketing lead.

Run with:  streamlit run dashboard/Home.py

Left: the decision dashboard. Right: the docked AI assistant panel, which
retrieves every number through the read-only tool layer (src/metrics.py —
the dashboard's own definitions). Dashboard filters flow into the chat live;
filter changes mid-answer are logged as hint text after the response.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "dashboard"))
sys.path.insert(0, str(ROOT))

import metrics  # noqa: E402
from config import (  # noqa: E402
    DB_PATH,
    MIN_MAILED_FOR_RANKING,
    SNAPSHOT_LATEST,
    UNMATCHED_BRAND_LABEL,
    UNMATCHED_CATEGORY_LABEL,
    UNNAMED_SEGMENT_LABEL,
)

from assistant.overlay import render_panel, render_sidebar_settings  # noqa: E402
from assistant.store import get_store  # noqa: E402

from components import (  # noqa: E402
    actions_panel,
    channel_view,
    kpi_row,
    list_source,
    month_compare,
    segment_ranking,
)

st.set_page_config(page_title="Campaign decision dashboard + AI assistant",
                   layout="wide")


# --------------------------------------------------------------------------
# Data loading (cache keyed on warehouse mtime → a refresh shows up instantly)
# --------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_data(_mtime: float):
    return metrics.load_campaign_records()


@st.cache_data(show_spinner=False)
def load_snapshot(_mtime: float) -> dict:
    if SNAPSHOT_LATEST.exists():
        return json.loads(SNAPSHOT_LATEST.read_text(encoding="utf-8"))
    return {}


def warehouse_mtime() -> float:
    return DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0


# --------------------------------------------------------------------------
# Sidebar: refresh + filters + assistant settings
# --------------------------------------------------------------------------
with st.sidebar:
    st.title("Filters & data")

    if not DB_PATH.exists():
        st.error("Warehouse not found. Run `python src/ingest.py` first.")
        st.stop()

    snapshot = load_snapshot(warehouse_mtime())
    run_at = snapshot.get("run_at", "unknown")
    st.caption(f"Data as of **{run_at}**")

    # --- Replacement workbook upload (works locally and on the deployed app)
    st.markdown("**📤 Replacement workbook**")
    uploads = st.file_uploader(
        "Upload replacement workbook(s)", type=["xlsx"],
        accept_multiple_files=True,
        help="Upload one or more of the three source workbooks. Files are saved "
             "to data/in/ under their canonical names and ingestion re-runs "
             "automatically — then ask the assistant 'What changed in the data?'")
    if st.button("Upload & refresh", width="stretch",
                 disabled=not uploads,
                 help="Validate the uploaded workbook(s), back up the current "
                      "files, then re-run ingestion. Invalid files are rejected "
                      "and the current data is left untouched."):
        try:
            import shutil
            import tempfile
            import ingest
            with tempfile.TemporaryDirectory() as td:
                staged: dict[str, Path] = {}
                mapping: list[str] = []
                for f in uploads:
                    tmp = Path(td) / f.name
                    tmp.write_bytes(f.getbuffer())
                    role = ingest.identify_role(f.name, ingest.read_workbook(tmp))
                    if role is None:
                        raise ValueError(
                            f"'{f.name}' does not match the structure of any of "
                            "the three source workbooks (results / response / "
                            "catalog) — nothing was applied.")
                    if role in staged:
                        raise ValueError(
                            f"'{f.name}' and '{staged[role].name}' both look like "
                            f"the '{role}' workbook — upload at most one per "
                            "workbook. Nothing was applied.")
                    staged[role] = tmp
                    mapping.append(f"{f.name} → **{role}**")

                # Validation gate: data/in/ is untouched until this passes
                frames = ingest.validate_candidate(staged)
                link = frames.get("_linkage", {})
                notes = ingest.commit_uploads(staged)
            snap = ingest.main()
            unmatched = link.get("results_offer_codes_unmatched", [])
            msg = (f"📤 Uploaded: {'; '.join(mapping)}. "
                   f"Files applied: {'; '.join(notes)}. "
                   f"Data refreshed at {snap.get('run_at')}.")
            if unmatched:
                msg += (f" Note: offer_code(s) without a catalog match: "
                        f"{unmatched} — these rows stay in totals.")
            get_store().add_note(msg + " Ask **“What changed in the data?”** "
                                    "to see the diff.")
            st.cache_data.clear()
            st.rerun()
        except Exception as e:
            st.error(f"Upload rejected — current data untouched. {e}")

    if st.button("🔄 Refresh data", width="stretch",
                 help="Re-runs the ingestion workflow (same as `python src/ingest.py`) "
                      "on the workbooks currently in data/in/."):
        with st.spinner("Re-ingesting source workbooks..."):
            import ingest
            snap = ingest.main()
        get_store().add_note(
            f"Data refreshed at {snap.get('run_at')} — every number now reflects the "
            f"new run. Ask **“What changed in the data?”** to see the diff.")
        st.cache_data.clear()
        st.rerun()

    df = load_data(warehouse_mtime())

    months = sorted(df["month"].dropna().unique().tolist())
    month_a = st.selectbox("Focus month (A)", months, index=len(months) - 1,
                           key="month_a")
    month_b = st.selectbox("Compare month (B)", months,
                           index=max(0, len(months) - 2), key="month_b")

    brands = sorted(df["brand"].fillna(UNMATCHED_BRAND_LABEL).unique().tolist())
    categories = sorted(df["category"].fillna(UNMATCHED_CATEGORY_LABEL).unique().tolist())
    list_sources = sorted(df["list_source"].dropna().unique().tolist())

    f_brands = st.multiselect("Catalog brand", brands, key="f_brands")
    f_categories = st.multiselect("Catalog category", categories, key="f_categories")
    f_sources = st.multiselect("List source", list_sources, key="f_sources")

    st.divider()
    st.caption(f"Segment ranking threshold: **≥ {MIN_MAILED_FOR_RANKING:,} mailed "
               f"after filters**, applied separately per compared month.")
    if st.button("Reset filters", width="stretch"):
        for k in ("month_a", "month_b", "f_brands", "f_categories", "f_sources"):
            st.session_state.pop(k, None)
        st.rerun()

    render_sidebar_settings()

filters = {
    "months": None,          # panels state their own period explicitly
    "brands": f_brands,
    "categories": f_categories,
    "list_sources": f_sources,
}
df_ctx = metrics.apply_filters(df, filters)

# --------------------------------------------------------------------------
# Filter-change tracking → chat hint log (incl. mid-response changes)
# --------------------------------------------------------------------------
store = get_store()
filter_state = {
    "months": [month_a, month_b],
    "brands": f_brands, "categories": f_categories, "list_sources": f_sources,
}
prev = st.session_state.get("last_filter_state")
if prev is not None and prev != filter_state:
    changes = []
    labels = {"months": "comparison months", "brands": "brand",
              "categories": "category", "list_sources": "list source"}
    for key in filter_state:
        before, after = prev.get(key), filter_state[key]
        if before != after:
            changes.append({
                "key": labels.get(key, key),
                "before": ", ".join(map(str, before)) if before else "(all)",
                "after": ", ".join(map(str, after)) if after else "(all)",
            })
    streaming_id = store.current_turn_id()
    store.log_filter_change(changes, turn_id=streaming_id)
    if streaming_id:
        store.add_live_flag(streaming_id, "filters changed — applies to next turn")
st.session_state["last_filter_state"] = filter_state

# --------------------------------------------------------------------------
# Layout: dashboard | AI assistant (collapsible + sticky via overlay CSS)
# --------------------------------------------------------------------------
chat_collapsed = st.session_state.get("chat_collapsed", False)
dash_col, chat_col = st.columns([1.85, 0.22] if chat_collapsed else [1.85, 1],
                                gap="large")

with dash_col:
    st.title("Direct-mail campaign decision dashboard")
    active = [x for x in (f_brands, f_categories, f_sources) for x in x]
    st.caption("Filters: " + (", ".join(active) if active else "none (all rows)") +
               " · money in source units · definitions: docs/METRICS.md")

    # 1 — headline KPI row (A with delta vs B)
    kpi_row.render(metrics.month_over_month(df_ctx, month_a, month_b))

    # 2 — month comparison trend
    month_compare.render(df_ctx, month_a, month_b)

    # 3 — segment rankings (threshold per month)
    segment_ranking.render(df_ctx, month_a, month_b)

    col_left, col_right = st.columns(2)
    with col_left:
        # 4 — list-source performance
        list_source.render(df_ctx)
    with col_right:
        # 5 — response / order-channel view
        channel_view.render(df_ctx)

    # 6 — recommended actions (deterministic; focus month A)
    actions_panel.render(df_ctx[df_ctx["month"] == month_a], month_a, month_b, df_ctx)

    # 7 — coverage notes
    st.divider()
    with st.expander("Data coverage & quality notes"):
        total_rows = len(df_ctx)
        matched = int(df_ctx["catalog_match"].sum()) if total_rows else 0
        named = df_ctx[df_ctx["segment_clean"].notna()]
        seg = metrics.segment_performance(named)
        excluded = int((~seg["qualifies"]).sum()) if not seg.empty else 0
        st.markdown(
            f"- **Catalog coverage:** {matched:,} of {total_rows:,} rows "
            f"({matched / total_rows * 100 if total_rows else 0:,.1f}%) match an `offer_code` "
            f"in the Offer Catalog. Unmatched rows (e.g. `HAR-M-ML118`) stay in all totals.")
        st.markdown(
            f"- **Predicted P/L:** `{snapshot.get('data_quality', {}).get('predicted_pl_blank', '?')}` "
            f"rows have a blank and "
            f"`{snapshot.get('data_quality', {}).get('predicted_pl_zero', '?')}` a zero "
            f"`predicted_pl` estimate. The dashboard headlines **actual** `net_pl` only.")
        st.markdown(
            f"- **Segment threshold:** {excluded} named segment(s) in this filter context fall "
            f"below {MIN_MAILED_FOR_RANKING:,} mailed and are excluded from rankings "
            f"(they remain in totals).")
        brand_merged = snapshot.get("data_quality", {}).get("brand_variants_merged", {})
        if brand_merged:
            st.markdown(
                f"- **Brand label merge (documented decision):** case variants merged — "
                f"`{brand_merged}`.")
        st.markdown(
            f"- **Unnamed segments** (blank label) are shown as "
            f"'{UNNAMED_SEGMENT_LABEL}' in totals and never enter rankings.")

with chat_col:
    render_panel(filters, month_a, month_b, df)
