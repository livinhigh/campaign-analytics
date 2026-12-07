"""Agent loop: streaming function-calling over the read-only tool layer.

Runs in a BACKGROUND THREAD (started by the overlay) so dashboard widget
reruns can never kill a streaming answer. Every event is written to the
thread-safe ChatStore; the UI polls it.

Two clients share one interface:
    complete(messages, tools, on_delta) -> Message(content, tool_calls)

- OpenAIClient: any OpenAI-compatible endpoint (chat.completions, streaming)
- FakeClient:   deterministic demo client used until an API key is configured
                and in automated tests. It still calls the REAL tools, so
                every number it shows is genuine.
"""
from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from assistant import tools as tools_mod  # noqa: E402
from assistant.prompts import SYSTEM_PROMPT, turn_context  # noqa: E402

MAX_TOOL_ROUNDS = 6


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class Message:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


# --------------------------------------------------------------------------
# Clients
# --------------------------------------------------------------------------
class OpenAIClient:
    """Streaming chat-completions client for any OpenAI-compatible endpoint."""

    def __init__(self, base_url: str, api_key: str, model: str):
        from openai import OpenAI
        self.client = OpenAI(base_url=base_url or None, api_key=api_key)
        self.model = model

    def complete(self, messages, tools, on_delta) -> Message:
        stream = self.client.chat.completions.create(
            model=self.model, messages=messages, tools=tools, stream=True)
        content: list[str] = []
        acc: dict[int, dict] = {}
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta is None:
                continue
            if delta.content:
                content.append(delta.content)
                on_delta(delta.content)
            for tc in (delta.tool_calls or []):
                slot = acc.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    slot["args"] += tc.function.arguments
        calls = []
        for i in sorted(acc):
            slot = acc[i]
            try:
                args = json.loads(slot["args"] or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(id=slot["id"] or f"call_{i}",
                                  name=slot["name"], arguments=args))
        return Message(content="".join(content), tool_calls=calls)


class FakeClient:
    """Deterministic demo client. Chooses tools from keywords, then composes
    an answer strictly from the real tool results. No network, no key."""

    def __init__(self, delay: float = 0.0):
        # small per-round latency in demo mode so the live progress stack is
        # visible (and mid-response filter changes can be observed)
        self.delay = delay

    def complete(self, messages, tools, on_delta) -> Message:
        if self.delay:
            import time
            time.sleep(self.delay)
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        if tool_msgs:
            content = self._compose(tool_msgs, messages)
            on_delta(content)
            return Message(content=content)
        # first round: pick tools from the user's LATEST question
        user_msgs = [m.get("content") or "" for m in messages
                     if m.get("role") == "user"]
        user_text = (user_msgs[-1] if user_msgs else "").lower()
        ctx = " ".join(m.get("content") or "" for m in messages
                       if m.get("role") == "system")
        month_a, month_b = self._months(ctx, user_text)
        calls, narration = self._pick_tools(user_text, month_a, month_b)
        if narration:
            on_delta(narration)
        return Message(content=narration, tool_calls=calls)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _months(ctx: str, user_text: str):
        m = re.findall(r"\d{4}-\d{2}", ctx)
        month_a, month_b = (m[0], m[1]) if len(m) >= 2 else (None, None)
        um = re.findall(r"\d{4}-\d{2}", user_text)
        if um:
            month_a = um[0]
            if len(um) > 1:
                month_b = um[1]
        return month_a, month_b

    @staticmethod
    def _pick_tools(user_text, month_a, month_b):
        calls, notes = [], []

        def add(name, args, note):
            calls.append(ToolCall(id=f"fake_{len(calls)}", name=name, arguments=args))
            notes.append(note)

        if any(k in user_text for k in ("changed", "refresh", "replacement", "diff")):
            add("compare_data_runs", {}, "Comparing the last two ingestion runs")
        elif any(k in user_text for k in ("action", "recommend", "scale", "pause")):
            if month_a:
                add("get_recommendations", {"month": month_a},
                    f"Computing recommended actions for {month_a}")
            else:
                add("get_recommendations", {}, "Computing recommended actions")
        elif any(k in user_text for k in ("segment", "rank", "top", "best", "worst")):
            if month_a:
                add("get_segment_rankings", {"month": month_a},
                    f"Ranking named segments for {month_a} (10k threshold applied per month)")
                if month_b:
                    add("get_segment_rankings", {"month": month_b},
                        f"Ranking named segments for {month_b} for comparison")
            else:
                add("get_segment_rankings", {"month": "2026-08"},
                    "Ranking named segments for 2026-08")
        elif any(k in user_text for k in ("channel", "order", "response", "refund")):
            add("get_channel_breakdown", {}, "Breaking down order channels and response metrics")
        elif any(k in user_text for k in ("list source", "external", "coop", "multis")):
            add("get_list_source_performance", {}, "Aggregating performance by list source")
        elif any(k in user_text for k in ("coverage", "quality", "match")):
            add("get_coverage", {}, "Checking data coverage and quality")
        elif any(k in user_text for k in ("month", "trend", "compare", "vs")):
            add("get_month_trend", {}, "Loading the month-by-month trend")
            if month_a and month_b:
                add("get_kpis", {"month_a": month_a, "month_b": month_b},
                    f"Comparing {month_a} vs {month_b}")
        else:
            add("get_kpis", {"month_a": month_a or "2026-08",
                             "month_b": month_b or "2026-07"},
                "Loading the headline metrics")
            add("get_recommendations", {"month": month_a},
                "Loading the recommended actions")
        return calls, "Checking the dashboard metrics — " + "; ".join(notes) + "."

    @staticmethod
    def _compose(tool_msgs, all_msgs) -> str:
        month_a, month_b = FakeClient._months(
            " ".join(m.get("content") or "" for m in all_msgs if m.get("role") == "system"), "")
        lines = []
        heading = "Dashboard numbers"
        for m in tool_msgs:
            try:
                data = json.loads(m["content"])
            except Exception:
                continue
            fn = m.get("name", "")
            if "totals_delta" in data:
                heading = "What changed after refresh"
                td = data.get("totals_delta", {})
                for k, v in td.items():
                    if isinstance(v, dict) and "delta" in v:
                        lines.append(f"- **{k}**: {v.get('before')} → {v.get('after')} "
                                     f"(delta {v['delta']:+})")
                for month, ch in (data.get("months_changed") or {}).items():
                    lines.append(f"- **{month}**: rows {ch['before']} → {ch['after']}")
                if not lines:
                    lines.append("- No material changes detected between the runs.")
            elif "qualifying_segments" in data:
                heading = "Segment rankings"
                lines.append(f"- **{data['month']}**: {data['qualifying_count']} "
                             f"segment(s) qualified "
                             f"({data['threshold_rule']}); "
                             f"{data['below_threshold_count']} below threshold.")
                for r in data["qualifying_segments"][:5]:
                    lines.append(f"- {r['segment']}: {r['net_pl_per_1000']:,.2f} per 1,000 "
                                 f"on {r['mailed']:,.0f} mailed")
            elif "channels" in data:
                heading = "Order channels and response"
                for c in data["channels"]:
                    lines.append(f"- {c['channel']}: {c['net_orders']:,.0f} net orders "
                                 f"({c['mix_pct']:.1f}% mix)")
                lines.append(f"- Response rate: {data['response_rate_per_1000']:,.2f} "
                             f"per 1,000 mailed; refund rate: "
                             f"{data['refund_rate'] and round(data['refund_rate'], 1)}%")
            elif "actions" in data:
                heading = "Recommended actions"
                if data.get("note"):
                    lines.append(f"- Note: {data['note']}")
                for a in data["actions"]:
                    lines.append(f"- **{a['type'].title()}** {a['segment']}: "
                                 f"{a['net_pl_per_1000']:,.2f} per 1,000 on "
                                 f"{a['mailed']:,.0f} mailed (impact {a['impact']:+,.2f})")
            elif "month_a" in data and "a" in data:
                heading = f"Headline metrics {data['month_a']} vs {data['month_b']}"
                a = data["a"]
                lines.append(f"- {data['month_a']}: mailed {a['mailed']:,.0f}; "
                             f"net P/L {a['net_pl']:,.2f}; "
                             f"per 1,000 {a['net_pl_per_1000']:,.2f}")
                b = data["b"]
                lines.append(f"- {data['month_b']}: mailed {b['mailed']:,.0f}; "
                             f"net P/L {b['net_pl']:,.2f}; "
                             f"per 1,000 {b['net_pl_per_1000']:,.2f}")
            elif "list_source" == fn or (isinstance(data.get("rows"), list)
                                         and data["rows"]
                                         and "list_source" in data["rows"][0]):
                heading = "List source performance"
                for r in data.get("rows", []):
                    lines.append(f"- {r['list_source']}: {r['net_pl']:,.2f} net P/L on "
                                 f"{r['mailed']:,.0f} mailed "
                                 f"({r['net_pl_per_1000']:,.2f} per 1,000)")
            elif "rows" in data and "catalog_match_pct" in data:
                heading = "Data coverage"
                lines.append(f"- {data['rows']:,} rows; catalog match "
                             f"{data['catalog_match_pct']:.1f}%; "
                             f"blank predicted_pl on {data['predicted_pl_blank_rows']:,} rows")
            else:
                lines.append(f"- {json.dumps(data)[:300]}")
        if not lines:
            return "### No data\nI could not retrieve numbers for that question."
        body = "\n".join(lines)
        period = f"*Filters and period: focus {month_a} vs {month_b} (dashboard filters applied).*"
        return f"### {heading}\n{period}\n{body}"


# --------------------------------------------------------------------------
# Turn runner
# --------------------------------------------------------------------------
def history_messages(store) -> list[dict]:
    """Compact conversation history (follow-up context) from the store."""
    out = []
    for m in store.messages:
        if m.get("role") == "user":
            out.append({"role": "user", "content": m["text"]})
        elif m.get("role") == "assistant" and m.get("text"):
            head = f"### {m['heading']}\n" if m.get("heading") else ""
            out.append({"role": "assistant", "content": head + m["text"]})
    return out


def _summarise(result: dict) -> str:
    q = result["query"]
    data = result["data"]
    if isinstance(data, dict) and "qualifying_segments" in data:
        return (f"{data['qualifying_count']} qualifying segment(s) for "
                f"{data['month']} — {data['below_threshold_count']} below threshold")
    if isinstance(data, dict) and "actions" in data:
        kinds = ", ".join(a["type"] for a in data["actions"]) or "none"
        return f"{len(data['actions'])} action(s): {kinds}"
    if isinstance(data, dict) and "totals_delta" in data:
        return ("runs compared: " + data["before_run"]["run_at"] + " → " +
                data["after_run"]["run_at"]) if not data.get("insufficient_runs") \
            else data.get("message", "insufficient runs")
    return f"{q['returned_rows']} row(s) returned"


def run_turn(user_text: str, filters: dict, month_a: str | None,
             month_b: str | None, store, client, df=None) -> None:
    """Execute one assistant turn (tool loop + final answer). Thread target."""
    history = history_messages(store)   # BEFORE the new turn (no double-count)
    turn_id = store.start_turn(user_text, filters)
    try:
        if df is None:
            import metrics
            df = metrics.load_campaign_records()
        api_messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": turn_context(filters, month_a, month_b)},
        ] + history + [{"role": "user", "content": user_text}]

        for _round in range(MAX_TOOL_ROUNDS):
            msg = client.complete(
                api_messages, tools_mod.TOOL_SCHEMAS,
                on_delta=lambda d: store.append_stream_delta(turn_id, d))

            if msg.tool_calls:
                store.promote_stream(turn_id, "narration")
                api_messages.append({
                    "role": "assistant",
                    "content": msg.content or None,
                    "tool_calls": [{"id": tc.id, "type": "function",
                                    "function": {"name": tc.name,
                                                 "arguments": json.dumps(tc.arguments)}}
                                   for tc in msg.tool_calls],
                })
                for tc in msg.tool_calls:
                    idx = store.add_tool(turn_id, tc.name, tc.arguments)
                    try:
                        result = tools_mod.call_tool(tc.name, tc.arguments, df, filters)
                        store.finish_tool(turn_id, idx, _summarise(result),
                                          result["query"])
                        payload = tools_mod.tool_result_text(result)
                    except Exception as e:  # tool failure is visible, not fatal
                        payload = json.dumps({"error": str(e)})
                        store.finish_tool(turn_id, idx, f"error: {e}", {
                            "function": tc.name, "parameters": tc.arguments,
                            "returned_rows": 0, "returned_data": payload})
                    api_messages.append({"role": "tool", "tool_call_id": tc.id,
                                         "content": payload,
                                         "name": tc.name})
                continue

            store.promote_stream(turn_id, "answer")
            break
        store.end_turn(turn_id)
    except Exception as e:
        store.append_stream_delta(turn_id, f"\n\n[error] {e}")
        store.promote_stream(turn_id, "answer")
        store.end_turn(turn_id, error=str(e))


def start_turn_thread(user_text, filters, month_a, month_b, store, client,
                      df=None):
    """Launch run_turn in a daemon thread (widget reruns can't kill it)."""
    t = threading.Thread(
        target=run_turn,
        args=(user_text, filters, month_a, month_b, store, client, df),
        daemon=True)
    t.start()
    return t
