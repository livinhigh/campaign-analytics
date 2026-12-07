"""Read-only tool layer for the AI assistant.

This is the "read-only data tool / query layer" the brief requires. Every
tool wraps functions from ``src/metrics.py`` (the dashboard's single source
of truth) and returns TWO things:

    {"data": ..., "query": {function, parameters, returned_rows, returned_data}}

so the chat UI can show "the tool call or query, its parameters and its
returned data" for every answer. The assistant never computes numbers
itself — it can only ask for them here.

Filters always come from the dashboard's active filter state; a model may
pass ``filter_override`` only when the user explicitly asked to change them.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import metrics  # noqa: E402
from config import (  # noqa: E402
    MIN_MAILED_FOR_RANKING,
    SNAPSHOT_DIR,
    UNMATCHED_BRAND_LABEL,
    UNMATCHED_CATEGORY_LABEL,
)

MAX_RETURN_ROWS = 50

FILTER_KEYS = ("months", "brands", "categories", "list_sources", "segments")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _jsonable(obj: Any) -> Any:
    """Convert pandas/numpy values to plain JSON-serialisable Python."""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, pd.DataFrame):
        return [_jsonable(r) for r in obj.to_dict(orient="records")]
    if isinstance(obj, pd.Series):
        return _jsonable(obj.to_dict())
    if isinstance(obj, (pd.Timestamp,)):
        return str(obj)
    if obj is pd.NaT:
        return None
    try:
        import numpy as np
        if isinstance(obj, np.generic):
            return obj.item()
    except Exception:
        pass
    if isinstance(obj, float) and (obj != obj):  # NaN
        return None
    return obj


def _pack(name: str, params: dict, rows: list | dict,
          returned_rows: int | None = None, filters: dict | None = None) -> dict:
    """Build the {data, query} envelope every tool returns.

    The payload always carries ``filters_applied`` so the LLM can see exactly
    which filter context each number came from (prevents mixing stale numbers
    from earlier turns into a filtered answer)."""
    shown = rows
    truncated = 0
    if isinstance(rows, list) and len(rows) > MAX_RETURN_ROWS:
        shown = rows[:MAX_RETURN_ROWS]
        truncated = len(rows) - MAX_RETURN_ROWS
    n = returned_rows if returned_rows is not None else (
        len(rows) if isinstance(rows, list) else 1)
    if isinstance(rows, list):
        data = {"rows": _jsonable(rows), "filters_applied": _jsonable(filters)}
    elif isinstance(rows, dict):
        data = {**_jsonable(rows), "filters_applied": _jsonable(filters)}
    else:
        data = _jsonable(rows)
    return {
        "data": data,
        "query": {
            "function": name,
            "parameters": _jsonable(params),
            "returned_rows": n,
            "returned_data": _jsonable(shown),
            "truncated_rows": truncated,
        },
    }


def effective_filters(active: dict | None, override: dict | None) -> dict:
    """Active dashboard filters, with explicit user-requested overrides applied."""
    f = {k: (active or {}).get(k) for k in FILTER_KEYS}
    for k in FILTER_KEYS:
        if override and k in override:
            f[k] = override[k]
    return f


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
def get_kpis(df: pd.DataFrame, filters: dict, month_a: str, month_b: str) -> dict:
    """Core metrics (volume mailed, actual Net P/L, Net P/L per 1,000 mailed)
    for two compared months, with deltas (month_a minus month_b)."""
    name = "get_kpis"
    ctx = metrics.apply_filters(df, filters)
    mom = metrics.month_over_month(ctx, month_a, month_b)
    params = {"month_a": month_a, "month_b": month_b, "filters": filters}
    return _pack(name, params, mom, returned_rows=1, filters=filters)


def get_month_trend(df: pd.DataFrame, filters: dict) -> dict:
    """The three core metrics per month (month of mail_date) over all months
    in the current filter context."""
    name = "get_month_trend"
    ctx = metrics.apply_filters(df, filters)
    mk = metrics.month_kpis(ctx)
    rows = mk.to_dict(orient="records")
    params = {"filters": filters}
    return _pack(name, params, rows, filters=filters)


def get_segment_rankings(df: pd.DataFrame, filters: dict, month: str,
                         min_mailed: int = MIN_MAILED_FOR_RANKING) -> dict:
    """Named-segment performance for ONE month. The threshold rule (named
    segments with >= min_mailed mailed AFTER filters) is applied to this month
    alone; it is evaluated separately for every compared month."""
    name = "get_segment_rankings"
    ctx = metrics.apply_filters(df, filters)
    seg = metrics.segment_rankings_for_month(ctx, month, min_mailed)
    qualifying = seg[seg["qualifies"]]
    params = {"month": month, "min_mailed": min_mailed, "filters": filters}
    result = _pack(name, params, qualifying.to_dict(orient="records"),
                   filters=filters)
    result["data"] = {
        "month": month,
        "qualifying_segments": _jsonable(qualifying.to_dict(orient="records")),
        "qualifying_count": int(len(qualifying)),
        "below_threshold_count": int((~seg["qualifies"]).sum()),
        "threshold_rule": f"named segments with >= {min_mailed:,} mailed after filters",
        "filters_applied": _jsonable(filters),
    }
    return result


def get_list_source_performance(df: pd.DataFrame, filters: dict) -> dict:
    """Performance by list_source label ('External' refers to the exact source
    label External)."""
    name = "get_list_source_performance"
    ctx = metrics.apply_filters(df, filters)
    tbl = metrics.list_source_performance(ctx)
    params = {"filters": filters}
    return _pack(name, params, tbl.to_dict(orient="records"), filters=filters)


def get_channel_breakdown(df: pd.DataFrame, filters: dict) -> dict:
    """Order/response channels (mail/phone/web/Unknown), channel mix %,
    response rate per 1,000 mailed and refund rate."""
    name = "get_channel_breakdown"
    ctx = metrics.apply_filters(df, filters)
    data = metrics.channel_performance(ctx)
    params = {"filters": filters}
    return _pack(name, params, data, filters=filters)


def get_recommendations(df: pd.DataFrame, filters: dict,
                        month: str | None = None) -> dict:
    """The two deterministic recommended actions (scale / pause / gather more
    evidence), each with the rate AND its mailing volume. If month is given,
    recommendations are computed for that focus month; otherwise all months in
    the filter context."""
    name = "get_recommendations"
    ctx = metrics.apply_filters(df, filters)
    if month:
        ctx = ctx[ctx["month"] == month]
    result = metrics.recommend_actions(
        ctx, context_note=(f"Focus month {month}" if month else "all months in context"))
    params = {"month": month, "filters": filters}
    return _pack(name, params, result, returned_rows=len(result["actions"]),
                 filters=filters)


def get_coverage(df: pd.DataFrame, filters: dict) -> dict:
    """Data coverage and quality under the current filters: catalog match %,
    unmatched rows, blank/zero predicted_pl counts, and how many named
    segments fall below the ranking threshold."""
    name = "get_coverage"
    ctx = metrics.apply_filters(df, filters)
    total = int(len(ctx))
    matched = int(ctx["catalog_match"].sum()) if total else 0
    seg = metrics.segment_performance(ctx)
    data = {
        "rows": total,
        "catalog_matched_rows": matched,
        "catalog_match_pct": (matched / total * 100) if total else None,
        "unmatched_rows": total - matched,
        "predicted_pl_blank_rows": int(ctx["predicted_pl"].isna().sum()),
        "predicted_pl_zero_rows": int((ctx["predicted_pl"] == 0).sum()),
        "named_segments": int(len(seg)),
        "segments_below_threshold": int((~seg["qualifies"]).sum()) if not seg.empty else 0,
        "threshold_rule": f"named segments with >= {MIN_MAILED_FOR_RANKING:,} mailed after filters",
    }
    params = {"filters": filters}
    return _pack(name, params, data, returned_rows=1, filters=filters)


def compare_data_runs(snapshots_dir: Path | None = None) -> dict:
    """Diff the two most recent ingestion run snapshots — 'what changed'
    after a data refresh (e.g. a replacement workbook). Compares totals,
    per-month values, qualifying segments and source files."""
    name = "compare_data_runs"
    snap_dir = Path(snapshots_dir) if snapshots_dir else SNAPSHOT_DIR
    runs = sorted(p for p in snap_dir.glob("run_*.json")
                  if p.name != "run_latest.json")
    params = {"snapshots_dir": str(snap_dir), "runs_found": len(runs)}
    if len(runs) < 2:
        data = {
            "insufficient_runs": True,
            "message": (f"Only {len(runs)} ingestion run snapshot(s) in {snap_dir}. "
                        "A 'what changed' comparison needs at least two runs — "
                        "refresh the data once more and retry."),
        }
        return _pack(name, params, data, returned_rows=1)

    import json as _json
    before = _json.loads(runs[-2].read_text(encoding="utf-8"))
    after = _json.loads(runs[-1].read_text(encoding="utf-8"))

    def _delta(b, a):
        if isinstance(b, (int, float)) and isinstance(a, (int, float)):
            return {"before": b, "after": a, "delta": a - b}
        return {"before": b, "after": a}

    totals_delta = {k: _delta(before.get("totals", {}).get(k),
                              after.get("totals", {}).get(k))
                    for k in sorted(set(before.get("totals", {})) |
                                    set(after.get("totals", {})))}

    months_changed = {}
    for m in sorted(set(before.get("months", {})) | set(after.get("months", {}))):
        b, a = before.get("months", {}).get(m), after.get("months", {}).get(m)
        if b != a:
            months_changed[m] = {
                "before": b, "after": a,
                "delta": ({k: (a or {}).get(k, 0) - (b or {}).get(k, 0)
                           for k in ("rows", "mailed", "net_pl", "net_orders")}
                          if a and b else None),
            }

    qb = before.get("segments", {}).get("qualifying_10k_by_month", {})
    qa = after.get("segments", {}).get("qualifying_10k_by_month", {})
    qual_changed = {}
    for m in sorted(set(qb) | set(qa)):
        bset, aset = set(qb.get(m, [])), set(qa.get(m, []))
        if bset != aset:
            qual_changed[m] = {"added": sorted(aset - bset),
                               "removed": sorted(bset - aset)}

    data = {
        "insufficient_runs": False,
        "before_run": {"run_at": before.get("run_at"),
                       "source_files": before.get("source_files")},
        "after_run": {"run_at": after.get("run_at"),
                      "source_files": after.get("source_files")},
        "source_files_changed": (before.get("source_files") !=
                                 after.get("source_files")),
        "totals_delta": totals_delta,
        "months_changed": months_changed,
        "qualifying_segments_changed": qual_changed,
        "catalog_unmatched_delta": _delta(
            before.get("catalog_unmatched", {}).get("rows"),
            after.get("catalog_unmatched", {}).get("rows")),
        "data_quality_changed": (before.get("data_quality") !=
                                 after.get("data_quality")),
    }
    return _pack(name, params, data, returned_rows=1)


# --------------------------------------------------------------------------
# OpenAI-compatible tool schemas + dispatch
# --------------------------------------------------------------------------
_FILTER_OVERRIDE_DESC = (
    "Optional explicit filter override — use ONLY when the user asks to change "
    "or drop a filter. Omit to use the dashboard's active filters. "
    "Keys: months, brands, categories, list_sources, segments (lists of strings; "
    "an empty list means no restriction).")

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_kpis",
        "description": "Volume mailed, actual Net P/L and Net P/L per 1,000 mailed "
                       "for two compared months, with deltas.",
        "parameters": {"type": "object", "properties": {
            "month_a": {"type": "string", "description": "Focus month, e.g. 2026-08"},
            "month_b": {"type": "string", "description": "Comparison month, e.g. 2026-07"},
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC},
        }, "required": ["month_a", "month_b"]}}},
    {"type": "function", "function": {
        "name": "get_month_trend",
        "description": "The three core metrics per month across all months in context.",
        "parameters": {"type": "object", "properties": {
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}}}}},
    {"type": "function", "function": {
        "name": "get_segment_rankings",
        "description": "Named-segment ranking for one month. Applies the "
                       ">= min_mailed-after-filters threshold to that month alone.",
        "parameters": {"type": "object", "properties": {
            "month": {"type": "string", "description": "e.g. 2026-08"},
            "min_mailed": {"type": "integer",
                           "description": "Threshold; default 10000 (the brief's rule)"},
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}},
            "required": ["month"]}}},
    {"type": "function", "function": {
        "name": "get_list_source_performance",
        "description": "Performance by list source (Internal, External, Multis, "
                       "Coops, ...). 'External' is the exact source label.",
        "parameters": {"type": "object", "properties": {
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}}}}},
    {"type": "function", "function": {
        "name": "get_channel_breakdown",
        "description": "Order channels (mail/phone/web/Unknown) with channel mix %, "
                       "response rate per 1,000 mailed and refund rate.",
        "parameters": {"type": "object", "properties": {
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}}}}},
    {"type": "function", "function": {
        "name": "get_recommendations",
        "description": "The two deterministic recommended actions (scale/pause/"
                       "gather evidence), each with rate and mailing volume.",
        "parameters": {"type": "object", "properties": {
            "month": {"type": "string",
                      "description": "Focus month; omit for all months in context"},
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}}}}},
    {"type": "function", "function": {
        "name": "get_coverage",
        "description": "Data coverage/quality: catalog match %, unmatched rows, "
                       "blank predicted_pl, segments below threshold.",
        "parameters": {"type": "object", "properties": {
            "filter_override": {"type": "object", "description": _FILTER_OVERRIDE_DESC}}}}},
    {"type": "function", "function": {
        "name": "compare_data_runs",
        "description": "Diff the two most recent ingestion snapshots: what changed "
                       "after a data refresh (replacement workbook).",
        "parameters": {"type": "object", "properties": {}}}},
]


def call_tool(name: str, args: dict, df: pd.DataFrame,
              active_filters: dict | None) -> dict:
    """Execute one tool call. This is the ONLY path from assistant to data."""
    args = args or {}
    f = effective_filters(active_filters, args.get("filter_override"))
    if name == "get_kpis":
        return get_kpis(df, f, args["month_a"], args["month_b"])
    if name == "get_month_trend":
        return get_month_trend(df, f)
    if name == "get_segment_rankings":
        return get_segment_rankings(df, f, args["month"],
                                    int(args.get("min_mailed", MIN_MAILED_FOR_RANKING)))
    if name == "get_list_source_performance":
        return get_list_source_performance(df, f)
    if name == "get_channel_breakdown":
        return get_channel_breakdown(df, f)
    if name == "get_recommendations":
        return get_recommendations(df, f, args.get("month"))
    if name == "get_coverage":
        return get_coverage(df, f)
    if name == "compare_data_runs":
        return compare_data_runs()
    raise ValueError(f"Unknown tool: {name}")


def tool_result_text(result: dict) -> str:
    """Compact text form of a tool result, fed back to the LLM."""
    return json.dumps(result["data"], default=str)[:6000]
