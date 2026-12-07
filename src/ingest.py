"""Ingest the three source workbooks into the read-only warehouse.

This is the project's *normal refresh workflow*:

    python src/ingest.py

Drop a replacement workbook into ``data/in/`` and re-run this command (or
press "Refresh data" in the dashboard) to refresh every downstream number.
The command is idempotent: it rebuilds ``data/warehouse/warehouse.db`` from
the source files and writes a timestamped run snapshot so the change between
two runs can be diffed later ("what changed?").
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import (  # noqa: E402
    BRAND_CASE_INSENSITIVE_MERGE,
    DB_PATH,
    INPUT_FILES,
    MIN_MAILED_FOR_RANKING,
    SEGMENT_TRIM_WHITESPACE,
    SNAPSHOT_DIR,
    SNAPSHOT_HISTORY_KEEP,
    SNAPSHOT_LATEST,
    UNNAMED_SEGMENT_LABEL,
    WAREHOUSE_DIR,
)

TABLE = "campaign_records"

# Content fingerprints: which columns prove which workbook a file IS.
# Identification is content-first (a file named 'results.xlsx' that actually
# contains response data is rejected, not misapplied).
ROLE_FINGERPRINTS = {
    "results": {"record_id", "mail_date", "mailed", "net_pl", "offer_code"},
    "response": {"record_id", "mail_orders", "gross_orders", "net_orders",
                 "refund_orders"},
    "catalog": {"offer_code", "brand", "category", "product_family"},
}


def read_workbook(path: Path) -> pd.DataFrame:
    df = pd.read_excel(path, engine="openpyxl")
    df.columns = [str(c).strip() for c in df.columns]
    return df


def identify_role(filename: str, df: pd.DataFrame) -> str | None:
    """Determine which of the three source workbooks a file IS.

    Primary signal: required columns (content fingerprint). Secondary signal:
    filename keyword. Returns None when the content matches no role — the
    upload is then rejected rather than applied under a guessed name."""
    cols = set(df.columns)
    content_hits = [role for role, fp in ROLE_FINGERPRINTS.items()
                    if fp.issubset(cols)]
    if len(content_hits) == 1:
        return content_hits[0]
    if len(content_hits) > 1:
        return None  # ambiguous — reject
    name = Path(filename).name.lower()
    name_hits = [role for role in ROLE_FINGERPRINTS if role in name]
    return name_hits[0] if len(name_hits) == 1 else None


def canonical_target(filename: str) -> Path:
    """Legacy helper: map a filename to its canonical path in data/in/."""
    name = Path(filename).name.lower()
    for key, path in INPUT_FILES.items():
        if key in name:
            return path
    return INPUT_FILES["results"].parent / Path(filename).name


# --------------------------------------------------------------------------
# Load
# --------------------------------------------------------------------------
def load_sources() -> dict[str, pd.DataFrame]:
    """Read the three workbooks. Structure is validated before anything else."""
    frames = {}
    for key, path in INPUT_FILES.items():
        if not path.exists():
            raise FileNotFoundError(
                f"Missing source workbook: {path}. "
                f"Place the three workbooks in {path.parent} and re-run."
            )
        frames[key] = pd.read_excel(path, engine="openpyxl")
        frames[key].columns = [str(c).strip() for c in frames[key].columns]
    return frames


def validate_sources(frames: dict[str, pd.DataFrame]) -> None:
    required = {
        "results": {"record_id", "mail_date", "campaign_group", "mailing_code",
                    "offer_code", "source_code", "segment", "list_source",
                    "mailed", "net_pl", "predicted_pl"},
        "response": {"record_id", "mail_orders", "phone_orders", "web_orders",
                     "unknown_orders", "gross_orders", "net_orders",
                     "refund_orders", "gross_sales", "refund_amount", "net_sales"},
        "catalog": {"offer_code", "brand", "category", "product_family"},
    }
    for key, cols in required.items():
        missing = cols - set(frames[key].columns)
        if missing:
            raise ValueError(f"{key} workbook is missing columns: {sorted(missing)}")
    if frames["results"]["record_id"].duplicated().any():
        raise ValueError("Campaign Results must have one row per record_id (duplicates found)")
    if frames["response"]["record_id"].duplicated().any():
        raise ValueError("Campaign Response must have one row per record_id (duplicates found)")
    if frames["catalog"]["offer_code"].duplicated().any():
        raise ValueError("Offer Catalog must have one row per offer_code (duplicates found)")


def validate_candidate(staged: dict[str, Path]) -> dict:
    """Validate a candidate upload set WITHOUT touching data/in/.

    ``staged`` maps role ('results'/'response'/'catalog') to a temporary file
    path. Staged files override the current ones; everything is loaded,
    schema-checked and cross-checked. Returns the loaded frames. Raises
    ValueError with a human-readable reason on any hard failure — the caller
    must then discard the staged files and leave data/in/ untouched."""
    frames = {}
    for key, path in INPUT_FILES.items():
        src = staged.get(key, path)
        if not src.exists():
            raise FileNotFoundError(f"Missing source workbook for '{key}': {src}")
        frames[key] = read_workbook(src)
    validate_sources(frames)

    # Cross-file linkage (informational, folded into the result)
    res_ids = set(frames["results"]["record_id"])
    rsp_ids = set(frames["response"]["record_id"])
    cat_codes = set(frames["catalog"]["offer_code"])
    frames["_linkage"] = {
        "results_without_response": len(res_ids - rsp_ids),
        "response_without_results": len(rsp_ids - res_ids),
        "results_offer_codes_unmatched": sorted(
            set(frames["results"]["offer_code"].dropna()) - cat_codes),
    }
    return frames


def commit_uploads(staged: dict[str, Path]) -> list[str]:
    """Move validated staged files into data/in/, backing up the replaced
    file next to it as '<name>.previous.xlsx'."""
    notes = []
    for key, src in staged.items():
        target = INPUT_FILES[key]
        if target.exists():
            backup = target.with_name(target.stem + ".previous.xlsx")
            shutil.copyfile(target, backup)
            notes.append(f"previous {target.name} backed up as {backup.name}")
        shutil.copyfile(src, target)
        notes.append(f"{src.name} → {target.name}")
    return notes


# --------------------------------------------------------------------------
# Clean & join
# --------------------------------------------------------------------------
def clean_and_join(frames: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, dict]:
    results = frames["results"].copy()
    response = frames["response"].copy()
    catalog = frames["catalog"].copy()

    # --- Results ---
    results["mail_date"] = pd.to_datetime(results["mail_date"], errors="coerce")
    if results["mail_date"].isna().any():
        raise ValueError("Campaign Results contains unparseable mail_date values")
    results["month"] = results["mail_date"].dt.strftime("%Y-%m")

    for col in ("mailed", "net_pl", "predicted_pl"):
        results[col] = pd.to_numeric(results[col], errors="coerce")

    # "Group named segments by their supplied label after trimming whitespace."
    seg = results["segment"]
    if SEGMENT_TRIM_WHITESPACE:
        seg = seg.apply(lambda s: s.strip() if isinstance(s, str) else s)
    seg = seg.apply(lambda s: s if isinstance(s, str) and s != "" else None)
    results["segment_clean"] = seg

    # --- Catalog: key check + brand label normalisation ---
    catalog["offer_code"] = catalog["offer_code"].apply(
        lambda s: s.strip() if isinstance(s, str) else s)
    for col in ("brand", "category", "product_family"):
        catalog[col] = catalog[col].apply(
            lambda s: s.strip() if isinstance(s, str) else s)

    brand_variants_merged: dict[str, list] = {}
    if BRAND_CASE_INSENSITIVE_MERGE:
        grouped = catalog.groupby(catalog["brand"].str.casefold(), dropna=True)["brand"]
        canonical = grouped.agg(lambda s: s.value_counts().index[0])
        variants = grouped.apply(lambda s: sorted(set(s.dropna())))
        brand_variants_merged = {k: v for k, v in variants.items() if len(v) > 1}
        catalog["brand"] = catalog["brand"].apply(
            lambda b: canonical.get(b.casefold(), b) if isinstance(b, str) else b)

    # Left join: "Keep all result rows in unfiltered totals, including rows
    # without a catalog match."
    df = results.merge(
        catalog.rename(columns={"offer_code": "offer_code"}),
        on="offer_code", how="left", validate="many_to_one")
    df["catalog_match"] = df["brand"].notna()

    # --- Response: 1:1 join on record_id ---
    for col in ("mail_orders", "phone_orders", "web_orders", "unknown_orders",
                "gross_orders", "net_orders", "refund_orders",
                "gross_sales", "refund_amount", "net_sales"):
        response[col] = pd.to_numeric(response[col], errors="coerce").fillna(0)
    df = df.merge(response, on="record_id", how="left", validate="one_to_one")

    quality = {
        "brand_variants_merged": brand_variants_merged,
        "segment_whitespace_trimmed": int(
            (results["segment"].apply(lambda s: isinstance(s, str) and s != s.strip())).sum()),
        "predicted_pl_blank": int(results["predicted_pl"].isna().sum()),
        "predicted_pl_zero": int((results["predicted_pl"] == 0).sum()),
    }
    return df, quality


# --------------------------------------------------------------------------
# Snapshot (powers "what changed?" later)
# --------------------------------------------------------------------------
def build_snapshot(df: pd.DataFrame, quality: dict) -> dict:
    months = {}
    for month, g in df.groupby("month"):
        months[month] = {
            "rows": int(len(g)),
            "mailed": int(g["mailed"].sum()),
            "net_pl": round(float(g["net_pl"].sum()), 2),
            "net_orders": int(g["net_orders"].sum()),
        }

    qualifying = {}
    named = df[df["segment_clean"].notna()]
    for month, g in named.groupby("month"):
        per_seg = g.groupby("segment_clean")["mailed"].sum()
        qualifying[month] = sorted(
            [s for s, v in per_seg.items() if v >= MIN_MAILED_FOR_RANKING])

    unmatched = df[~df["catalog_match"]]
    src_files = {}
    for key, path in INPUT_FILES.items():
        st = path.stat()
        src_files[key] = {
            "file": path.name,
            "size_bytes": st.st_size,
            "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }

    return {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "source_files": src_files,
        "row_counts": {
            "joined_rows": int(len(df)),
            "distinct_record_id": int(df["record_id"].nunique()),
        },
        "date_range": [str(df["mail_date"].min().date()), str(df["mail_date"].max().date())],
        "totals": {
            "mailed": int(df["mailed"].sum()),
            "net_pl": round(float(df["net_pl"].sum()), 2),
            "gross_orders": int(df["gross_orders"].sum()),
            "net_orders": int(df["net_orders"].sum()),
            "refund_orders": int(df["refund_orders"].sum()),
        },
        "months": months,
        "segments": {
            "distinct_named": int(df["segment_clean"].nunique()),
            "qualifying_10k_by_month": qualifying,
        },
        "list_source": {str(k): int(v) for k, v in
                        df["list_source"].value_counts(dropna=False).items()},
        "catalog_unmatched": {
            "offer_codes": sorted(unmatched["offer_code"].dropna().unique().tolist()),
            "rows": int(len(unmatched)),
            "mailed": int(unmatched["mailed"].sum()),
        },
        "data_quality": quality,
    }


def write_snapshot(snapshot: dict) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = SNAPSHOT_DIR / f"run_{stamp}.json"
    path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    shutil.copyfile(path, SNAPSHOT_LATEST)
    # prune history
    history = sorted(SNAPSHOT_DIR.glob("run_*.json"))
    for old in history[:-SNAPSHOT_HISTORY_KEEP]:
        if old.name != "run_latest.json":
            old.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main() -> dict:
    """Full refresh. Returns the run snapshot (used by the dashboard button)."""
    WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)
    frames = load_sources()
    validate_sources(frames)
    df, quality = clean_and_join(frames)

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        df.to_sql(TABLE, conn, if_exists="replace", index=False)

    snapshot = build_snapshot(df, quality)
    write_snapshot(snapshot)

    print(f"[ingest] {len(df):,} rows -> {DB_PATH}")
    print(f"[ingest] period {snapshot['date_range'][0]} .. {snapshot['date_range'][1]}, "
          f"mailed={snapshot['totals']['mailed']:,}, net_pl={snapshot['totals']['net_pl']:,.2f}")
    print(f"[ingest] snapshot -> {SNAPSHOT_LATEST}")
    return snapshot


if __name__ == "__main__":
    main()
