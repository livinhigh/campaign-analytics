# Campaign Decision Dashboard + AI Assistant

Candidate brief — Senior Data Analytics + AI Engineer. **Phase 1: decision dashboard**
(phase 2: AI assistant, reusing the same metric layer).

**Live demo:** https://campaign-analytics-cfwfxd4avrwukgmnekxtkr.streamlit.app
(source: https://github.com/livinhigh/campaign-analytics — the demo runs with a
configured LLM; without a key the assistant falls back to demo mode, see below).

## Run instructions

```bash
pip install -r requirements.txt
python src/ingest.py                  # build the warehouse from data/in/
streamlit run dashboard/Home.py       # dashboard + AI assistant (right panel)
python tests/test_metrics.py          # validation checks (optional)
python tests/test_tools.py            # assistant tool-layer checks (optional)
```

## Configure the AI assistant (optional — works without a key)

Copy `.env.example` to `.env` and fill in your approved model access:

```
LLM_BASE_URL=https://api.openai.com/v1   # or any OpenAI-compatible endpoint
LLM_API_KEY=...                          # never commit this
LLM_MODEL=gpt-4o
```

Without a key the chat runs in **demo mode**: a deterministic local client over
the same read-only tools, so every number it shows is still genuine.

The assistant panel **stays visible while scrolling** the dashboard and can be
**collapsed** via the ◀ button (it shrinks to a 💬 button; the dashboard then
uses the full width).

## Demo mode — keywords & example questions

The demo client routes each question by keyword (only the **latest** message is
matched) and always answers with real numbers from the read-only tools.
Questions may include an ISO month (e.g. `2026-08`) to set the period;
otherwise the dashboard's focus/compare months are used.

| Your question contains | Tools used | Example questions |
|---|---|---|
| `changed`, `refresh`, `replacement`, `diff` | `compare_data_runs` | "What changed in the data?" · "Anything different after the refresh?" |
| `action`, `recommend`, `scale`, `pause` | `get_recommendations` | "Which actions do you recommend?" · "What should we scale in 2026-08?" |
| `segment`, `rank`, `top`, `best`, `worst` | `get_segment_rankings` (focus + compare month) | "Top segments in the focus month" · "Best and worst segments in 2026-08" |
| `channel`, `order`, `response`, `refund` | `get_channel_breakdown` | "How are the order channels performing?" · "What is the refund rate?" |
| `list source`, `external`, `coop`, `multis` | `get_list_source_performance` | "How is the External list source doing?" |
| `coverage`, `quality`, `match` | `get_coverage` | "What is the data coverage?" |
| `month`, `trend`, `compare`, `vs` | `get_month_trend` (+ `get_kpis`) | "Compare the months" · "Trend of net P/L per 1,000" |
| *(anything else)* | `get_kpis` + `get_recommendations` | "What are the headline metrics?" |

Notes:

- Every answer shows its **period, filters and numbers**, and every tool call
  is expandable (function, parameters, returned data) — identical to live-LLM
  mode.
- Filters set on the dashboard flow into every question; a filter change during
  an answer is logged as a hint line after it.
- Demo mode adds a small latency per step so the live progress stack is
  visible.
- To switch to a live model: copy `.env.example` → `.env` and fill
  `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` (or use the **Assistant
  settings** panel in the sidebar / Streamlit secrets when deployed).

## Demo script (the replacement-workbook moment)

1. Open the dashboard. Point at the KPI row: volume mailed, **actual** Net P/L,
   Net P/L per 1,000 mailed (source units).
2. Ask the assistant e.g. *"What should we scale in August?"* — show the
   expandable tool call (function, parameters, returned data) under the answer.
3. Change a filter mid-answer → the answer finishes with the current response,
   then logs *"Filters changed while answering …"* as a hint; next answers use
   the new filters.
4. **Refresh moment:** drop the replacement workbook into `data/in/`, press
   🔄 *Refresh data* (or `python src/ingest.py`), then in the SAME chat ask
   *"What changed in the data?"* — the assistant diffs the two run snapshots
   and answers: what changed → what deserves attention → which action first
   (rate + volume) → what still needs checking.

## What is where

| Path | Purpose |
|------|---------|
| `data/in/` | The three source workbooks (Campaign Results / Campaign Response / Offer Catalog) |
| `src/ingest.py` | One-command refresh: clean, join, load warehouse + run snapshot |
| `src/metrics.py` | **Single source of truth** for every metric definition and the action rules |
| `src/config.py` | Thresholds and documented data-quality toggles |
| `dashboard/Home.py` | The one-screen decision dashboard + assistant integration |
| `assistant/tools.py` | **Read-only tool layer** — the assistant's only path to data |
| `assistant/agent.py` | Streaming function-calling loop (background thread) + demo client |
| `assistant/overlay.py` | Chat panel: live progress, tool expanders, turn headings, hint lines |
| `assistant/store.py` | Message store + filter-change log (thread-safe, session-scoped) |
| `docs/METRICS.md` | Written metric definitions, action logic and validation checks |
| `tests/test_metrics.py` | Runnable checks: totals tie-out, threshold logic, joins, actions |
| `tests/test_tools.py` | Tool-layer + agent checks incl. filter carry-forward and hints |

## Metric summary

- **Volume mailed** = `SUM(mailed)`
- **Actual Net P/L** = `SUM(net_pl)` (never `predicted_pl` — it is a source estimate)
- **Net P/L per 1,000 mailed** = `SUM(net_pl) / SUM(mailed) × 1000` (ratio of sums)
- Segment rankings: named segments with **≥ 10,000 mailed after filters**,
  applied **separately per compared month**
- Catalog is **left-joined** on `offer_code`; rows without a catalog match stay in totals
- Money is shown **in source units**

Full definitions and the "how it was checked" table: [`docs/METRICS.md`](docs/METRICS.md).
