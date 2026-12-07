"""Docked chat panel: live progress stack, tool transparency, turn headings,
filter chips and mid-response filter-change hints.

Layout: a scrollable message container re-rendered by a fragment every 0.5 s
(so a streaming answer survives dashboard widget reruns), with the input form
below it outside the fragment.
"""
from __future__ import annotations

import json

import streamlit as st

from assistant import agent as agent_mod
from assistant.config_llm import load_llm_config, make_client
from assistant.store import ChatStore, get_store

QUICK_QUESTIONS = [
    "What changed in the data?",
    "Which actions do you recommend?",
    "Top segments in the focus month",
    "How are the order channels performing?",
]

TOOL_ICONS = {"running": "⏳", "done": "✅", "error": "❌"}

# CSS: makes the chat column sticky while the dashboard scrolls. The marker
# span (#chat-anchor) inside the chat column lets :has() pick out exactly the
# chat column wrapper — no fragile nth-child selectors.
LAYOUT_CSS = """
<style>
div[data-testid="stHorizontalBlock"]:has(#chat-anchor) > div[data-testid="stColumn"]:last-child {
    position: sticky;
    top: 4.25rem;
    align-self: flex-start;
    max-height: calc(100vh - 5.5rem);
    overflow-y: auto;
    overflow-x: hidden;
    padding-right: 0.5rem;
}
</style>
<span id="chat-anchor"></span>
"""


def inject_layout() -> None:
    st.markdown(LAYOUT_CSS, unsafe_allow_html=True)


# --------------------------------------------------------------------------
# Sidebar: LLM settings
# --------------------------------------------------------------------------
def render_sidebar_settings() -> None:
    with st.sidebar.expander("Assistant settings", expanded=False):
        overrides = st.session_state.get("llm_overrides", {})
        base = st.text_input("LLM base URL", value=overrides.get("LLM_BASE_URL", ""),
                             placeholder="https://api.openai.com/v1",
                             help="OpenAI-compatible endpoint. Falls back to the "
                                  "LLM_BASE_URL env var / .env file.")
        model = st.text_input("Model", value=overrides.get("LLM_MODEL", ""),
                              placeholder="gpt-4o",
                              help="LLM_MODEL env var / .env fallback.")
        key = st.text_input("API key", value=overrides.get("LLM_API_KEY", ""),
                            type="password",
                            help="Kept in this session only — prefer the .env file.")
        if st.button("Apply assistant settings"):
            st.session_state["llm_overrides"] = {
                "LLM_BASE_URL": base.strip(),
                "LLM_MODEL": model.strip(),
                "LLM_API_KEY": key.strip(),
            }
            st.rerun()
        cfg = load_llm_config(st.session_state.get("llm_overrides"))
        if cfg["demo_mode"]:
            st.caption("⚠ **Demo mode** — no API key configured. The chat uses a "
                       "deterministic local client over the same read-only tools. "
                       "Add `LLM_API_KEY` to `.env` for live LLM answers.")
        else:
            st.caption(f"Live LLM: `{cfg['LLM_MODEL']}` via `{cfg['LLM_BASE_URL']}`")


# --------------------------------------------------------------------------
# Question submission
# --------------------------------------------------------------------------
def _client():
    cfg = load_llm_config(st.session_state.get("llm_overrides"))
    if cfg["demo_mode"]:
        return agent_mod.FakeClient(delay=2.5), cfg
    return make_client(cfg), cfg


def submit_question(text: str, filters: dict, month_a: str, month_b: str,
                    df) -> None:
    store = get_store()
    text = text.strip()
    if not text:
        return
    if store.is_streaming():
        # brief: wait for the current response — queue the message
        store.set_pending(text)
        st.toast("Queued — will run after the current answer.")
        return
    client, _ = _client()
    agent_mod.start_turn_thread(text, filters, month_a, month_b, store, client, df)


# --------------------------------------------------------------------------
# Message rendering (inside the fragment)
# --------------------------------------------------------------------------
def _fmt_params(params: dict) -> str:
    s = json.dumps(params, default=str)
    return s if len(s) <= 90 else s[:87] + "..."


def _render_tool(tool: dict) -> None:
    icon = TOOL_ICONS.get(tool.get("status"), "•")
    label = f"{icon} `{tool['name']}` `{_fmt_params(tool.get('params') or {})}`"
    if tool.get("summary"):
        label += f" — {tool['summary']}"
    with st.expander(label, expanded=False):
        st.caption("Tool call / parameters")
        st.json(tool.get("params") or {})
        q = tool.get("query")
        if q:
            st.caption(f"Returned data — {q.get('returned_rows', 0)} row(s)"
                       + (f" (showing first {len(q.get('returned_data') or [])})"
                          if q.get("truncated_rows") else ""))
            data = q.get("returned_data")
            if isinstance(data, list) and data and isinstance(data[0], dict):
                st.dataframe(data, width="stretch", hide_index=True)
            else:
                st.json(data)


def _render_turn(m: dict) -> None:
    if m.get("role") == "note":
        st.info(m["text"])
        return
    if m.get("role") == "user":
        with st.chat_message("user"):
            st.markdown(m["text"])
        return

    streaming = m.get("ended_at") is None
    with st.chat_message("assistant"):
        if m.get("heading"):
            st.markdown(f"#### {m['heading']}")
        if m.get("narration"):
            st.caption(f"_{m['narration']}_")
        for tool in m.get("tools", []):
            _render_tool(tool)
        if streaming:
            live = " ".join(f"⚠ {f}" for f in m.get("live_flags", []))
            status = "🔍 Working…" + (f" {live}" if live else "")
            st.markdown(status)
            if m.get("streaming_text"):
                st.markdown(m["streaming_text"])
        else:
            if m.get("text"):
                st.markdown(m["text"])
            if m.get("error"):
                st.error(f"Turn failed: {m['error']}")
        for hint in m.get("hints", []):
            st.caption(f"ℹ️ **{hint}**")


def _render_messages() -> None:
    """Kept for tests; the live fragment is built inside render_panel so it can
    start queued questions with the current filters."""
    store = get_store()
    for m in store.messages:
        _render_turn(m)


# --------------------------------------------------------------------------
# Panel
# --------------------------------------------------------------------------
def render_panel(filters: dict, month_a: str, month_b: str, df) -> None:
    inject_layout()

    # ---- collapsed state: slim strip with an expand button ----------------
    if st.session_state.get("chat_collapsed"):
        st.markdown("### 🤖")
        if st.button("💬 Chat", key="expand_chat", width="stretch",
                     help="Open the AI assistant panel"):
            st.session_state["chat_collapsed"] = False
            st.rerun()
        return

    store = get_store()
    cfg = load_llm_config(st.session_state.get("llm_overrides"))

    h1, h2 = st.columns([4.2, 1])
    h1.markdown("### 🤖 AI assistant")
    if h2.button("◀ Collapse", key="collapse_chat", width="stretch",
                 help="Collapse the assistant panel (stays available as a button)"):
        st.session_state["chat_collapsed"] = True
        st.rerun()
    chips = [f"**{k}**: {', '.join(map(str, v))}" for k, v in (filters or {}).items()
             if v]
    st.caption(("Active filters: " + " · ".join(chips)) if chips
               else "Active filters: none (all rows)")
    st.caption(f"Comparison: **{month_a}** vs **{month_b}** · "
               + ("demo mode (no LLM key)" if cfg["demo_mode"]
                  else f"model `{cfg['LLM_MODEL']}`"))

    with st.container(height=520, border=False):
        @st.fragment(run_every=0.5)
        def _messages_fragment():
            s = get_store()
            # a question queued during a streaming answer starts when it finishes
            if s.pending_user and not s.is_streaming():
                queued = s.pop_pending()
                if queued:
                    client, _ = _client()
                    agent_mod.start_turn_thread(queued, filters, month_a,
                                                month_b, s, client, df)
            for m in s.messages:
                _render_turn(m)

        _messages_fragment()

    with st.form("chat_form", clear_on_submit=True):
        cols = st.columns([5, 1])
        q = cols[0].text_input("Ask about the campaign data",
                               key="chat_input_text",
                               label_visibility="collapsed",
                               placeholder="e.g. which segment should we scale?")
        sent = cols[1].form_submit_button("Send", width="stretch")
    if sent and q.strip():
        submit_question(q, filters, month_a, month_b, df)

    st.caption("Quick asks:")
    qcols = st.columns(2)
    for i, quick in enumerate(QUICK_QUESTIONS):
        if qcols[i % 2].button(quick, key=f"quick_{i}", width="stretch"):
            submit_question(quick, filters, month_a, month_b, df)
