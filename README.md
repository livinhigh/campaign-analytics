# Campaign Decision Dashboard + AI Assistant

Candidate brief — Senior Data Analytics + AI Engineer. **Phase 1: decision dashboard**
(phase 2: AI assistant, reusing the same metric layer).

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
