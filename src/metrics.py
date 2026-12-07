"""Metric definitions — the single source of truth.

Both the dashboard and (later) the AI assistant call THESE functions and no
others, so their numbers can never diverge. See docs/METRICS.md for the
written definitions and the validation checks.

    Volume mailed            = SUM(mailed)
    Actual Net P/L           = SUM(net_pl)            (never predicted_pl)
    Net P/L per 1,000 mailed = SUM(net_pl) / SUM(mailed) * 1000
                               (ratio of sums, NOT an average of per-row rates)

All money is in source units. The warehouse is opened read-only.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (  # noqa: E402
    DB_PATH,
    MIN_MAILED_FOR_RANKING,
    UNMATCHED_BRAND_LABEL,
    UNMATCHED_CATEGORY_LABEL,
    UNNAMED_SEGMENT_LABEL,
)


# --------------------------------------------------------------------------
# Data access (read-only query layer)
# --------------------------------------------------------------------------
def load_campaign_records(db_path: Path = DB_PATH) -> pd.DataFrame:
    """Load the joined warehouse table. Read-only by construction."""
    uri = f"file:{db_path.as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        df = pd.read_sql("SELECT * FROM campaign_records", conn)
    df["mail_date"] = pd.to_datetime(df["mail_date"])
    if "catalog_match" in df.columns:
        # SQLite stores booleans as 0/1 integers; restore logical dtype
        df["catalog_match"] = df["catalog_match"].astype(bool)
    return df


def apply_filters(df: pd.DataFrame, filters: dict | None) -> pd.DataFrame:
    """Apply the dashboard filter context. None / empty = no restriction.

    Recognised keys: months, brands, categories, list_sources, segments.
    """
    if not filters:
        return df
    out = df
    if filters.get("months"):
        out = out[out["month"].isin(filters["months"])]
    if filters.get("brands"):
        brands = out["brand"].fillna(UNMATCHED_BRAND_LABEL)
        out = out[brands.isin(filters["brands"])]
    if filters.get("categories"):
        cats = out["category"].fillna(UNMATCHED_CATEGORY_LABEL)
        out = out[cats.isin(filters["categories"])]
    if filters.get("list_sources"):
        out = out[out["list_source"].isin(filters["list_sources"])]
    if filters.get("segments"):
        segs = out["segment_clean"].fillna(UNNAMED_SEGMENT_LABEL)
        out = out[segs.isin(filters["segments"])]
    return out


# --------------------------------------------------------------------------
# Core metrics
# --------------------------------------------------------------------------
def kpis(df: pd.DataFrame) -> dict:
    """The three mandated metrics for an arbitrary filtered frame."""
    mailed = float(df["mailed"].sum())
    net_pl = float(df["net_pl"].sum())
    rate = (net_pl / mailed * 1000) if mailed else None
    return {
        "mailed": mailed,
        "net_pl": net_pl,
        "net_pl_per_1000": rate,
    }


def month_kpis(df: pd.DataFrame) -> pd.DataFrame:
    """The three core metrics per month (month of mail_date)."""
    rows = []
    for month, g in df.groupby("month"):
        k = kpis(g)
        rows.append({"month": month, **k, "rows": int(len(g))})
    out = pd.DataFrame(rows)
    return out.sort_values("month").reset_index(drop=True) if not out.empty else out


def month_over_month(df: pd.DataFrame, month_a: str, month_b: str) -> dict:
    """KPIs for two compared months plus deltas (A minus B)."""
    ka = kpis(df[df["month"] == month_a])
    kb = kpis(df[df["month"] == month_b])
    delta = {}
    for key in ("mailed", "net_pl", "net_pl_per_1000"):
        if ka[key] is not None and kb[key] is not None:
            delta[key] = ka[key] - kb[key]
        else:
            delta[key] = None
    return {"month_a": month_a, "month_b": month_b, "a": ka, "b": kb, "delta": delta}


# --------------------------------------------------------------------------
# Segment performance & the 10k rule
# --------------------------------------------------------------------------
def segment_performance(df: pd.DataFrame,
                        min_mailed: int = MIN_MAILED_FOR_RANKING) -> pd.DataFrame:
    """Named-segment performance in the current filter context.

    ``qualifies`` = the 10k-after-filters rule. Unnamed segments (blank label)
    stay in totals but never enter the rankings.
    """
    named = df[df["segment_clean"].notna()]
    if named.empty:
        return pd.DataFrame(columns=["segment", "mailed", "net_pl",
                                     "net_pl_per_1000", "net_orders", "qualifies"])
    g = named.groupby("segment_clean").agg(
        mailed=("mailed", "sum"),
        net_pl=("net_pl", "sum"),
        net_orders=("net_orders", "sum"),
    ).reset_index().rename(columns={"segment_clean": "segment"})
    g["net_pl_per_1000"] = g.apply(
        lambda r: (r["net_pl"] / r["mailed"] * 1000) if r["mailed"] else None, axis=1)
    g["qualifies"] = g["mailed"] >= min_mailed
    return g.sort_values("net_pl_per_1000", ascending=False).reset_index(drop=True)


def segment_rankings_for_month(df: pd.DataFrame, month: str,
                               min_mailed: int = MIN_MAILED_FOR_RANKING) -> pd.DataFrame:
    """Ranking table for ONE month — the threshold is applied per month,
    separately for every compared month (as the brief requires)."""
    return segment_performance(df[df["month"] == month], min_mailed)


# --------------------------------------------------------------------------
# List source & channel views
# --------------------------------------------------------------------------
def list_source_performance(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("list_source", dropna=False).agg(
        mailed=("mailed", "sum"),
        net_pl=("net_pl", "sum"),
        net_orders=("net_orders", "sum"),
        rows=("record_id", "count"),
    ).reset_index()
    g["net_pl_per_1000"] = g.apply(
        lambda r: (r["net_pl"] / r["mailed"] * 1000) if r["mailed"] else None, axis=1)
    return g.sort_values("net_pl_per_1000", ascending=False).reset_index(drop=True)


CHANNELS = [("mail_orders", "Mail"), ("phone_orders", "Phone"),
            ("web_orders", "Web"), ("unknown_orders", "Unknown")]


def channel_performance(df: pd.DataFrame) -> dict:
    """Response/order-channel view (supporting metrics 4-6).

    channel mix %         = channel net orders / SUM(net_orders)
    response rate / 1,000 = SUM(net_orders) / SUM(mailed) * 1000
    refund rate           = SUM(refund_orders) / SUM(gross_orders)
    """
    mailed = float(df["mailed"].sum())
    net_orders = float(df["net_orders"].sum())
    gross_orders = float(df["gross_orders"].sum())
    refund_orders = float(df["refund_orders"].sum())

    channels = []
    for col, label in CHANNELS:
        orders = float(df[col].sum())
        channels.append({
            "channel": label,
            "net_orders": orders,
            "mix_pct": (orders / net_orders * 100) if net_orders else None,
            # a channel's orders against total mailings
            "orders_per_1000_mailed": (orders / mailed * 1000) if mailed else None,
        })
    return {
        "channels": channels,
        "net_orders": net_orders,
        "gross_orders": gross_orders,
        "refund_orders": refund_orders,
        "response_rate_per_1000": (net_orders / mailed * 1000) if mailed else None,
        "refund_rate": (refund_orders / gross_orders * 100) if gross_orders else None,
    }


# --------------------------------------------------------------------------
# Recommended actions — deterministic, no LLM
# --------------------------------------------------------------------------
def recommend_actions(df: pd.DataFrame,
                      min_mailed: int = MIN_MAILED_FOR_RANKING,
                      context_note: str = "") -> dict:
    """Exactly two concrete actions for the marketing lead.

    Policy (locked): Scale = best net_pl_per_1000 among qualifying segments;
    Pause = worst (negative) rate among qualifying segments; if nothing
    qualifies for pausing, the second card becomes "gather more evidence"
    (attractive rate but below the 10k threshold). Cards are ordered by
    financial impact (|rate| * mailed / 1000).

    Every number returned here is recomputable from segment_performance()
    on the same filter context — the dashboard shows both side by side.
    """
    seg = segment_performance(df, min_mailed)
    qualifying = seg[seg["qualifies"]]
    note_parts = [p for p in [context_note] if p]

    if qualifying.empty:
        return {
            "actions": [],
            "note": ("Insufficient coverage for recommendations: no named segment "
                     f"reaches {min_mailed:,} mailed in the current filter context. "
                     "Widen the filters or gather more evidence before acting."),
        }

    actions = []

    # --- Scale: best rate among qualifying segments ---
    scale_row = qualifying.iloc[0]  # segment_performance sorts by rate desc
    rank = int((qualifying["net_pl_per_1000"] > scale_row["net_pl_per_1000"]).sum()) + 1
    actions.append(_action("scale", scale_row, min_mailed,
                           evidence=(f"Ranked #{rank} of {len(qualifying)} qualifying "
                                     f"segments by Net P/L per 1,000. "
                                     f"Threshold: ≥{min_mailed:,} mailed after filters.")))

    # --- Pause: worst negative rate among qualifying segments ---
    losing = qualifying[qualifying["net_pl_per_1000"] < 0].sort_values(
        "net_pl_per_1000", ascending=True)
    if not losing.empty:
        pause_row = losing.iloc[0]
        actions.append(_action("pause", pause_row, min_mailed,
                               evidence=(f"Lowest Net P/L per 1,000 of {len(losing)} "
                                         f"qualifying segments currently losing money "
                                         f"({len(qualifying)} qualifying in total).")))
    else:
        # Fallback: high rate but thin evidence (below threshold)
        below = seg[(~seg["qualifies"]) & (seg["mailed"] > 0)]
        below = below[below["net_pl_per_1000"] > 0].sort_values(
            "net_pl_per_1000", ascending=False)
        if below.empty:
            note_parts.append(
                "All qualifying segments are profitable and no below-threshold "
                "segment shows a positive rate — only one action is supported "
                "by the current evidence.")
        else:
            ev_row = below.iloc[0]
            actions.append(_action("evidence", ev_row, min_mailed,
                                   evidence=(f"Attractive rate but only "
                                             f"{int(ev_row['mailed']):,} mailed — below the "
                                             f"{min_mailed:,} threshold, so the evidence is "
                                             f"too thin to scale or pause.")))

    # Biggest financial impact first
    actions.sort(key=lambda a: abs(a["impact"]), reverse=True)
    return {"actions": actions, "note": " ".join(note_parts) if note_parts else None}


def _action(kind: str, row: pd.Series, min_mailed: int, evidence: str) -> dict:
    rate = float(row["net_pl_per_1000"])
    mailed = float(row["mailed"])
    return {
        "type": kind,                       # scale | pause | evidence
        "segment": row["segment"],
        "net_pl_per_1000": rate,            # the rate
        "mailed": mailed,                   # its mailing volume
        "impact": rate * mailed / 1000,     # == net_pl on that segment
        "evidence": evidence,
    }
