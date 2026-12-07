"""Validation checks for the AI assistant's read-only tool layer and agent.

Run with:  python tests/test_tools.py     (also pytest-compatible)

Proves the brief's assistant requirements:
- every tool goes through metrics.py and returns (data, query display)
- filters carry forward into tool calls
- the agent dispatches tools and formats a heading per turn
- mid-response filter changes are logged as hint text after the response
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from assistant import agent as agent_mod  # noqa: E402
from assistant import tools  # noqa: E402
from assistant.store import ChatStore  # noqa: E402
import metrics  # noqa: E402

DF = metrics.load_campaign_records()
NO_FILTERS = {"months": None, "brands": [], "categories": [], "list_sources": []}


def test_tools_return_data_and_query_display():
    """Every tool call returns {data, query{function, parameters, returned_rows}}."""
    calls = [
        ("get_kpis", {"month_a": "2026-08", "month_b": "2026-07"}),
        ("get_month_trend", {}),
        ("get_segment_rankings", {"month": "2026-08"}),
        ("get_list_source_performance", {}),
        ("get_channel_breakdown", {}),
        ("get_recommendations", {"month": "2026-08"}),
        ("get_coverage", {}),
    ]
    for name, args in calls:
        r = tools.call_tool(name, args, DF, NO_FILTERS)
        q = r["query"]
        assert q["function"] == name, f"{name}: wrong function label"
        assert "parameters" in q and "returned_rows" in q, f"{name}: query incomplete"
        assert "returned_data" in q, f"{name}: no returned data shown"
    print(f"  {len(calls)} tools return data + query display OK")


def test_tool_kpis_tie_to_metrics():
    """Tool numbers == metrics.py numbers (same definitions)."""
    r = tools.call_tool("get_kpis", {"month_a": "2026-08", "month_b": "2026-07"},
                        DF, NO_FILTERS)
    mom = r["data"]
    expected = metrics.month_over_month(DF, "2026-08", "2026-07")
    assert abs(mom["a"]["net_pl"] - expected["a"]["net_pl"]) < 1e-9
    assert abs(mom["a"]["net_pl_per_1000"] - expected["a"]["net_pl_per_1000"]) < 1e-9
    print("  tool KPIs tie to metrics.py OK")


def test_threshold_per_month_in_tool():
    r = tools.call_tool("get_segment_rankings", {"month": "2026-08"}, DF, NO_FILTERS)
    assert r["data"]["qualifying_count"] == 23, r["data"]["qualifying_count"]
    r2 = tools.call_tool("get_segment_rankings", {"month": "2026-07"}, DF, NO_FILTERS)
    assert r2["data"]["qualifying_count"] == 13, r2["data"]["qualifying_count"]
    print("  per-month threshold in tools OK (Aug 23, Jul 13)")


def test_filters_carry_into_tools():
    """Active filters change tool results (filter carry-forward mechanism)."""
    f = dict(NO_FILTERS, brands=["Nutrinova"])
    all_r = tools.call_tool("get_kpis", {"month_a": "2026-08", "month_b": "2026-07"},
                            DF, NO_FILTERS)["data"]
    filt_r = tools.call_tool("get_kpis", {"month_a": "2026-08", "month_b": "2026-07"},
                             DF, f)["data"]
    assert filt_r["a"]["mailed"] < all_r["a"]["mailed"], "filter had no effect"
    assert filt_r["a"]["mailed"] == float(
        DF[(DF["month"] == "2026-08") & (DF["brand"] == "Nutrinova")]["mailed"].sum())
    print("  filters carry into tool calls OK")


def test_compare_data_runs_detects_change():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)
        base = {"run_at": "2026-12-07T10:00:00", "totals": {"mailed": 100, "net_pl": 10.0},
                "months": {"2026-08": {"rows": 5, "mailed": 100, "net_pl": 10.0,
                                       "net_orders": 1}},
                "segments": {"qualifying_10k_by_month": {"2026-08": ["SegA"]}},
                "source_files": {"results": {"file": "a.xlsx"}},
                "catalog_unmatched": {"rows": 1},
                "data_quality": {}}
        (p / "run_20261207_100000.json").write_text(json.dumps(base))
        new = json.loads(json.dumps(base))
        new["run_at"] = "2026-12-07T11:00:00"
        new["totals"] = {"mailed": 150, "net_pl": -5.0}
        new["months"]["2026-08"]["net_pl"] = -5.0
        new["segments"]["qualifying_10k_by_month"] = {"2026-08": ["SegB"]}
        (p / "run_20261207_110000.json").write_text(json.dumps(new))

        r = tools.compare_data_runs(p)
        d = r["data"]
        assert not d["insufficient_runs"]
        assert d["totals_delta"]["mailed"]["delta"] == 50
        assert d["totals_delta"]["net_pl"]["delta"] == -15.0
        assert d["qualifying_segments_changed"]["2026-08"]["added"] == ["SegB"]
        assert d["qualifying_segments_changed"]["2026-08"]["removed"] == ["SegA"]
    print("  snapshot diff detects changes OK")


class RecordingClient(agent_mod.FakeClient):
    """FakeClient that also records what it saw (for history assertions)."""
    def __init__(self):
        super().__init__()
        self.seen = []

    def complete(self, messages, tools, on_delta):
        self.seen.append(list(messages))
        return super().complete(messages, tools, on_delta)


def test_agent_turn_heading_and_tools():
    store = ChatStore()
    client = RecordingClient()
    agent_mod.run_turn("Which actions do you recommend?", NO_FILTERS,
                       "2026-08", "2026-07", store, client, DF)
    turn = store.messages[-1]
    assert turn["ended_at"] is not None
    assert turn["heading"], "no heading extracted"
    assert turn["text"] and not turn["text"].startswith("###")
    assert turn["tools"], "no tools dispatched"
    for t in turn["tools"]:
        assert t["status"] == "done" and t["query"] is not None
    # follow-up history contains the previous exchange but not twice the user msg
    history_users = [m for m in client.seen[0] if m.get("role") == "user"]
    assert len(history_users) == 1
    print(f"  agent turn OK: heading='{turn['heading']}', "
          f"{len(turn['tools'])} tool(s) dispatched")


def test_mid_response_filter_change_logged_as_hint():
    store = ChatStore()

    class MidTurnFilterChanger(agent_mod.FakeClient):
        def complete(self, messages, tools, on_delta):
            # simulates the user changing dashboard filters DURING the answer
            store.log_filter_change(
                [{"key": "brand", "before": "(all)", "after": "Nutrinova"}],
                turn_id=store.current_turn_id())
            return super().complete(messages, tools, on_delta)

    agent_mod.run_turn("What are the headline metrics?", NO_FILTERS,
                       "2026-08", "2026-07", store,
                       MidTurnFilterChanger(), DF)
    turn = store.messages[-1]
    assert any("Filters changed while answering" in h for h in turn["hints"]), \
        f"no filter-change hint logged: {turn['hints']}"
    print("  mid-response filter change logged as hint OK")


def test_fake_client_uses_latest_question_only():
    """Keyword routing must look at the LATEST user message, not the history."""
    client = agent_mod.FakeClient()
    messages = [
        {"role": "user", "content": "What changed in the data?"},
        {"role": "assistant", "content": "### What changed\nNothing much."},
        {"role": "user", "content": "Top segments in the focus month"},
    ]
    msg = client.complete(messages, tools.TOOL_SCHEMAS, lambda d: None)
    names = [tc.name for tc in msg.tool_calls]
    assert "compare_data_runs" not in names, f"history leaked into routing: {names}"
    assert "get_segment_rankings" in names, names
    print(f"  fake-client routing OK: {names}")


TESTS = [test_tools_return_data_and_query_display, test_tool_kpis_tie_to_metrics,
         test_threshold_per_month_in_tool, test_filters_carry_into_tools,
         test_compare_data_runs_detects_change,
         test_agent_turn_heading_and_tools,
         test_mid_response_filter_change_logged_as_hint,
         test_fake_client_uses_latest_question_only]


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
