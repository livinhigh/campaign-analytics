"""Session-scoped message store + filter-change log.

Everything lives in st.session_state and is guarded by a lock because the
agent loop runs in a BACKGROUND THREAD (so dashboard widget reruns can never
kill a streaming answer). The chat UI polls this store via a fragment.

Turn structure (one dict per entry in ``messages``):

    {"role": "user", "text", "filters", "at"}
    {"role": "assistant", "turn_id", "heading", "narration", "text",
     "tools": [ {name, params, status, summary, query} ],
     "streaming_text", "streaming_kind", "hints": [...], "live_flags": [...],
     "started_at", "ended_at", "error"}
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Any


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


class ChatStore:
    # Bump when the class shape changes: session_state keeps old instances
    # alive across Streamlit code reloads, so get_store() rebuilds on mismatch.
    SCHEMA_VERSION = 2

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.messages: list[dict] = []
        self.filter_log: list[dict] = []
        self.pending_user: str | None = None
        self.turn_counter = 0
        self.last_filters: dict | None = None

    # -- filter change log ----------------------------------------------
    def log_filter_change(self, changes: list[dict],
                          turn_id: str | None = None) -> None:
        """Record a dashboard filter transition (called on every rerun).

        ``turn_id`` is the assistant turn that was streaming when the change
        happened (None = no turn active). end_turn() attaches hints by this
        tag, which is race-free compared to timestamp windows."""
        with self.lock:
            self.filter_log.append({
                "at": _now(),
                "changes": changes,
                "turn_id": turn_id,
            })

    def changes_during(self, started_at: str, ended_at: str | None = None) -> list[dict]:
        with self.lock:
            return [e for e in self.filter_log
                    if e["at"] >= started_at and (ended_at is None or e["at"] <= ended_at)]

    # -- turn lifecycle --------------------------------------------------
    def start_turn(self, user_text: str, filters: dict) -> str:
        with self.lock:
            self.turn_counter += 1
            turn_id = f"t{self.turn_counter}"
            self.messages.append({"role": "user", "text": user_text,
                                  "filters": dict(filters or {}),
                                  "at": _now()})
            self.messages.append({
                "role": "assistant", "turn_id": turn_id,
                "heading": None, "narration": None, "text": None,
                "tools": [], "streaming_text": "", "streaming_kind": None,
                "hints": [], "live_flags": [],
                "started_at": _now(), "ended_at": None, "error": None,
            })
            return turn_id

    def _turn(self, turn_id: str) -> dict:
        for m in reversed(self.messages):
            if m.get("turn_id") == turn_id:
                return m
        raise KeyError(f"unknown turn {turn_id}")

    # -- streaming buffer ------------------------------------------------
    def append_stream_delta(self, turn_id: str, delta: str) -> None:
        with self.lock:
            self._turn(turn_id)["streaming_text"] += delta

    def promote_stream(self, turn_id: str, kind: str, heading: str | None = None) -> None:
        """kind = 'narration' (pre-tool-call text) or 'answer' (final answer)."""
        with self.lock:
            t = self._turn(turn_id)
            text = t["streaming_text"].strip()
            t["streaming_text"] = ""
            if kind == "narration":
                if text:
                    t["narration"] = ((t["narration"] + "\n" + text)
                                      if t["narration"] else text)
            else:
                if text.startswith("###"):
                    first, _, rest = text.partition("\n")
                    t["heading"] = first.lstrip("#").strip()
                    text = rest.strip()
                elif heading:
                    t["heading"] = heading
                elif not t["heading"] and text:
                    t["heading"] = " ".join(text.split()[:6])
                if text:
                    t["text"] = ((t["text"] + "\n\n" + text) if t["text"] else text)

    # -- tools -----------------------------------------------------------
    def add_tool(self, turn_id: str, name: str, params: dict) -> int:
        with self.lock:
            t = self._turn(turn_id)
            t["tools"].append({"name": name, "params": params,
                               "status": "running", "summary": None,
                               "query": None})
            return len(t["tools"]) - 1

    def finish_tool(self, turn_id: str, idx: int, summary: str,
                    query: dict) -> None:
        with self.lock:
            t = self._turn(turn_id)
            tool = t["tools"][idx]
            tool["status"] = "done"
            tool["summary"] = summary
            tool["query"] = query

    # -- hints & live flags ---------------------------------------------
    def add_hint(self, turn_id: str, text: str) -> None:
        with self.lock:
            self._turn(turn_id)["hints"].append(text)

    def add_note(self, text: str) -> None:
        """System-style note (e.g. 'data refreshed') shown between turns."""
        with self.lock:
            self.messages.append({"role": "note", "text": text, "at": _now()})

    def add_live_flag(self, turn_id: str, text: str) -> None:
        with self.lock:
            t = self._turn(turn_id)
            if text not in t["live_flags"]:
                t["live_flags"].append(text)

    def end_turn(self, turn_id: str, error: str | None = None) -> None:
        """Close the turn and append filter-change hint lines for any filter
        transition that happened while this turn was streaming (the brief's
        'wait for the current response, then log the change')."""
        with self.lock:
            t = self._turn(turn_id)
            t["ended_at"] = _now()
            if error:
                t["error"] = error
            events = [e for e in self.filter_log if e.get("turn_id") == turn_id]
            for e in events:
                summary = "; ".join(
                    f"{c['key']}: {c['before']} → {c['after']}" for c in e["changes"])
                t["hints"].append(
                    f"Filters changed while answering ({summary}). "
                    "This answer used the previous filters — the next answer "
                    "will use the new ones.")

    # -- state queries ---------------------------------------------------
    def current_turn_id(self) -> str | None:
        with self.lock:
            if self.messages and self.messages[-1].get("role") == "assistant" \
                    and self.messages[-1].get("ended_at") is None:
                return self.messages[-1]["turn_id"]
            return None

    def is_streaming(self) -> bool:
        with self.lock:
            return bool(self.messages) and self.messages[-1].get("role") == "assistant" \
                and self.messages[-1].get("ended_at") is None

    def set_pending(self, text: str) -> None:
        with self.lock:
            self.pending_user = text

    def pop_pending(self) -> str | None:
        with self.lock:
            p, self.pending_user = self.pending_user, None
            return p


def get_store() -> ChatStore:
    """Session-state singleton (created on first use, rebuilt on schema change)."""
    import streamlit as st
    store = st.session_state.get("chat_store")
    if store is None or getattr(store, "SCHEMA_VERSION", 0) != ChatStore.SCHEMA_VERSION:
        store = ChatStore()
        st.session_state["chat_store"] = store
    return store
