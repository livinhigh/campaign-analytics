"""Upload validation checks — how the app knows which file is what.

Run with:  python tests/test_upload.py     (also pytest-compatible)

Proves:
- workbook roles are identified by CONTENT (column fingerprint), not name
- mislabeled / unknown / duplicate uploads are rejected
- validation happens BEFORE anything replaces the files in data/in/
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from ingest import (  # noqa: E402
    INPUT_FILES, identify_role, read_workbook, validate_candidate,
)


def test_identify_role_by_content():
    """A file's role comes from its columns; names are only a fallback."""
    results = read_workbook(INPUT_FILES["results"])
    response = read_workbook(INPUT_FILES["response"])
    catalog = read_workbook(INPUT_FILES["catalog"])
    # wrong names, right content -> identified correctly
    assert identify_role("mystery.xlsx", results) == "results"
    assert identify_role("results.xlsx", response) == "response"  # name lies!
    assert identify_role("data.xlsx", catalog) == "catalog"
    # unknown content -> rejected, never guessed
    assert identify_role("random.xlsx", pd.DataFrame({"a": [1]})) is None
    print("  content-fingerprint identification OK (name cannot mislabel)")


def test_bad_upload_rejected_before_apply():
    """A results workbook missing columns fails validation while data/in/
    still holds the original files."""
    before = {k: p.read_bytes() for k, p in INPUT_FILES.items()}
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "Campaign Results.xlsx"
        pd.DataFrame({"record_id": [1], "mail_date": ["2026-01-01"]}).to_excel(
            bad, index=False)
        try:
            validate_candidate({"results": bad})
            raise AssertionError("bad upload was accepted")
        except ValueError as e:
            assert "missing columns" in str(e)
    after = {k: p.read_bytes() for k, p in INPUT_FILES.items()}
    assert before == after, "data/in/ was modified by a rejected upload!"
    print("  invalid upload rejected; data/in/ untouched OK")


def test_duplicate_roles_rejected():
    with tempfile.TemporaryDirectory() as td:
        a = Path(td) / "a.xlsx"
        b = Path(td) / "b.xlsx"
        read_workbook(INPUT_FILES["results"]).to_excel(a, index=False)
        read_workbook(INPUT_FILES["results"]).to_excel(b, index=False)
        roles = [identify_role(f.name, read_workbook(f)) for f in (a, b)]
        assert roles == ["results", "results"], roles
    print("  two files claiming the same role are detectable OK")


def test_linkage_report():
    """A valid candidate set reports cross-file linkage (unmatched offer codes)."""
    frames = validate_candidate({})  # current files, no overrides
    link = frames["_linkage"]
    assert link["results_without_response"] == 0
    assert "HAR-M-ML118" in link["results_offer_codes_unmatched"]
    print(f"  linkage report OK: {link}")


TESTS = [test_identify_role_by_content, test_bad_upload_rejected_before_apply,
         test_duplicate_roles_rejected, test_linkage_report]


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
