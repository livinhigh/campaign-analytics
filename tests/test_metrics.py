"""Validation checks — the runnable answer to "how did you define and check
the metrics you chose?"

Run with:  python tests/test_metrics.py     (also pytest-compatible)

The checks recompute the headline numbers INDEPENDENTLY from the raw source
workbooks (via openpyxl) and compare them against the warehouse + metric
functions. If ingest or metrics ever drift from the source of truth, this
fails.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import openpyxl  # noqa: E402

import metrics  # noqa: E402
from config import INPUT_FILES, MIN_MAILED_FOR_RANKING  # noqa: E402

# Independently observed facts about the supplied workbooks (from profiling).
EXPECTED_ROWS = 3835
EXPECTED_UNMATCHED_OFFER = "HAR-M-ML118"
EXPECTED_QUALIFYING_BY_MONTH = {  # named segments >= 10k mailed, per month
    "2026-04": 10, "2026-05": 9, "2026-06": 7, "2026-07": 13, "2026-08": 23,
}


def raw_results():
    """Read Campaign Results.xlsx directly — no ingest code involved."""
    wb = openpyxl.load_workbook(INPUT_FILES["results"], read_only=True, data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    wb.close()
    header = rows[0]
    return [dict(zip(header, r)) for r in rows[1:]]


def test_totals_tie_out():
    """With no filters, warehouse totals == raw workbook sums, including rows
    without a catalog match."""
    rows = raw_results()
    raw_mailed = sum(r["mailed"] or 0 for r in rows)
    raw_net_pl = sum(r["net_pl"] or 0 for r in rows)

    df = metrics.load_campaign_records()
    assert len(df) == EXPECTED_ROWS, f"row count {len(df)} != {EXPECTED_ROWS}"
    k = metrics.kpis(df)
    assert k["mailed"] == raw_mailed, f"mailed {k['mailed']} != raw {raw_mailed}"
    assert abs(k["net_pl"] - raw_net_pl) < 0.01, f"net_pl {k['net_pl']} != raw {raw_net_pl}"
    print(f"  totals tie-out OK: mailed={raw_mailed:,} net_pl={raw_net_pl:,.2f} "
          f"(unmatched rows included)")


def test_rate_is_ratio_of_sums():
    """net_pl_per_1000 = total net_pl / total mailed * 1000 — recomputed from
    the raw workbook for a sample segment."""
    rows = raw_results()
    seg = "0-3 Month Multi"
    seg_rows = [r for r in rows if (r["segment"] or "").strip() == seg]
    raw_mailed = sum(r["mailed"] or 0 for r in seg_rows)
    raw_net_pl = sum(r["net_pl"] or 0 for r in seg_rows)
    expected = raw_net_pl / raw_mailed * 1000

    df = metrics.load_campaign_records()
    perf = metrics.segment_performance(df)
    got = float(perf.loc[perf["segment"] == seg, "net_pl_per_1000"].iloc[0])
    assert abs(got - expected) < 1e-9, f"{seg}: {got} != {expected}"
    print(f"  ratio-of-sums OK: {seg} = {expected:,.4f} per 1,000")


def test_threshold_applied_per_month():
    """The 10k-after-filters rule, counted independently per month."""
    rows = raw_results()
    per_month: dict[str, dict[str, int]] = {}
    for r in rows:
        seg = (r["segment"] or "").strip() or None
        if seg is None:
            continue
        month = r["mail_date"].strftime("%Y-%m")
        per_month.setdefault(month, {})
        per_month[month][seg] = per_month[month].get(seg, 0) + (r["mailed"] or 0)

    df = metrics.load_campaign_records()
    for month, expected_n in EXPECTED_QUALIFYING_BY_MONTH.items():
        raw_n = sum(1 for v in per_month[month].values() if v >= MIN_MAILED_FOR_RANKING)
        ranking = metrics.segment_rankings_for_month(df, month)
        got_n = int(ranking["qualifies"].sum())
        assert raw_n == expected_n, f"{month}: raw count {raw_n} != expected {expected_n}"
        assert got_n == expected_n, f"{month}: metrics count {got_n} != expected {expected_n}"
    print(f"  threshold OK per month: {EXPECTED_QUALIFYING_BY_MONTH}")


def test_join_integrity():
    """Response joins 1:1; exactly one catalog-unmatched offer code; unmatched
    rows are retained."""
    df = metrics.load_campaign_records()
    assert df["record_id"].nunique() == EXPECTED_ROWS, "record_id not unique 1:1"
    assert df["net_orders"].notna().all(), "response join produced nulls"

    unmatched = df[~df["catalog_match"]]
    codes = set(unmatched["offer_code"].dropna())
    assert codes == {EXPECTED_UNMATCHED_OFFER}, f"unexpected unmatched codes: {codes}"
    assert unmatched["mailed"].sum() > 0, "unmatched rows dropped from totals"
    print(f"  joins OK: 1:1 record_id, unmatched {codes} kept "
          f"({unmatched['mailed'].sum():,} mailed)")


def test_actions_reproducible():
    """Every recommended action must tie out to segment_performance() numbers."""
    df = metrics.load_campaign_records()
    result = metrics.recommend_actions(df)
    assert 1 <= len(result["actions"]) <= 2, "must give at most two actions"
    perf = metrics.segment_performance(df)
    for a in result["actions"]:
        row = perf[perf["segment"] == a["segment"]].iloc[0]
        assert abs(a["net_pl_per_1000"] - float(row["net_pl_per_1000"])) < 1e-9
        assert a["mailed"] == float(row["mailed"])
        assert abs(a["impact"] - a["net_pl_per_1000"] * a["mailed"] / 1000) < 1e-6
        if a["type"] in ("scale", "pause"):
            assert row["qualifies"], f"{a['type']} action must pass the 10k rule"
        else:
            assert not row["qualifies"], "evidence action must be below threshold"
    types = [a["type"] for a in result["actions"]]
    print(f"  actions OK: {types} -> " +
          "; ".join(f"{a['type']}: {a['segment']} "
                    f"({a['net_pl_per_1000']:,.2f}/1,000 on {a['mailed']:,.0f})"
                    for a in result["actions"]))


TESTS = [test_totals_tie_out, test_rate_is_ratio_of_sums,
         test_threshold_applied_per_month, test_join_integrity,
         test_actions_reproducible]


if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        print(f"[test] {t.__name__}")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL: {e}")
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} checks passed")
    sys.exit(1 if failed else 0)
