# Metrics & Recommended Actions — Definitions

> Deliverable documentation for the Candidate Brief (Senior Data Analytics + AI Engineer).
> This file ships with the project as `docs/METRICS.md` and is the written defense for:
> *"Be ready to explain how you defined and checked the metrics you chose."*

---

## 1. Core metrics (mandated by the brief)

| # | Metric | Formula | Source | Definition & rationale |
|---|--------|---------|--------|------------------------|
| 1 | **Volume mailed** | `SUM(mailed)` | Campaign Results | A per-row count; summed as-is over the filtered rows. |
| 2 | **Actual Net P/L** | `SUM(net_pl)` | Campaign Results | The reported **actual** P/L. Deliberately not `predicted_pl`, which is a source estimate and is blank/zero on 444 of 3,835 rows. |
| 3 | **Net P/L per 1,000 mailed** | `SUM(net_pl) / SUM(mailed) × 1000` | derived | Normalised profitability: profit for every 1,000 letters mailed. Allows fair comparison between segments of different sizes. |

### Key definition decision: ratio of sums, not average of ratios

`net_pl_per_1000` is computed on **aggregates** (`total net_pl / total mailed × 1000`),
never as the average of per-row rates. A row with `mailed = 1` would otherwise carry
the same weight as a row with 200,000 mailed. This is the single most important
calculation check and is unit-tested.

### Money units

All money is shown **in source units**. The workbooks do not state a currency, so the
dashboard never labels figures with a currency symbol.

---

## 2. Supporting metrics (introduced by us — for the response/order-channel view)

The brief requires *"one response or order-channel view to help explain campaign
performance"* and permits additional metrics. We add exactly three:

| # | Metric | Formula | Source | Why it is defensible |
|---|--------|---------|--------|----------------------|
| 4 | **Channel mix %** | `channel net orders / SUM(net_orders)` for mail / phone / web / **Unknown** | Campaign Response | Directly serves the required channel view. `Unknown` is a source channel bucket and is always kept visible, never redistributed. |
| 5 | **Response rate per 1,000 mailed** | `SUM(net_orders) / SUM(mailed) × 1000` | Campaign Response + Results | Uses the same "per 1,000" convention as the headline rate — consistent and easy to explain. |
| 6 | **Refund rate** | `SUM(refund_orders) / SUM(gross_orders)` | Campaign Response | Explains *why* a mailing with healthy gross orders ends with weak net P/L. Guard: if `gross_orders = 0`, the rate is `n/a`, not infinity. |

Nothing else is shown as a metric. Month-over-month deltas are just the core metrics
compared between two months; the "expected impact" on action cards is `rate × volume`,
a restatement of the core rate, not a new measure.

### Deliberately excluded

- `predicted_pl`-based metrics (source estimate; at most an optional diagnostic, never a headline)
- ROAS / cost-based metrics — the data contains no cost column
- Currency conversion — forbidden by the brief ("money is shown in source units")
- `gross_sales` / `net_sales` on the dashboard — available but not needed to decide scale/pause

---

## 3. Rules that are not metrics

| Rule | Definition |
|------|-----------|
| **Month** | Month of `mail_date` (e.g., 2026-04-01 → "2026-04"). |
| **Named segment** | `segment` is non-null and non-blank after trimming whitespace. |
| **10,000 mailed threshold** | A segment enters the demo rankings only if `SUM(mailed) ≥ 10,000` **after filters**, evaluated **separately per compared month**. |
| **Catalog join** | Left join Offer Catalog on `offer_code`. Rows without a catalog match (e.g., `HAR-M-ML118`, 42,204 mailed) remain in unfiltered totals; brand/category filters naturally exclude them. |
| **Segment grouping** | Grouped by the supplied label **after trimming whitespace**. |
| **Brand labels** | Case variants (`House Of Man` / `House of Man` / `House of man`) are merged case-insensitively into one brand, shown with a visible data-quality note. (Toggle in `config.py` to show raw labels instead.) |
| **External lists** | "External" refers to the exact `list_source` value `External`. |
| **Response join** | Campaign Response joins 1:1 on `record_id` (verified against source). |

---

## 4. Recommended actions — how they are generated

**The actions are deterministic and rule-based — no LLM is involved in selecting them.**
The numbers must be reproducible and tie out exactly to the on-screen tables; a
transparent algorithm is defensible in a way that an LLM's judgment call is not. The
phase-2 AI assistant calls the same function and only adds narrative explanation.

### 4.1 Function

```
recommend_actions(filters) -> exactly two action objects
```

Runs in the **current filter context** (brand, category, list_source, compared months),
so filtering the dashboard changes the recommendations accordingly.

### 4.2 Archetypes (the brief's verbs: scale / pause / gather more evidence)

| Archetype | Selection rule | Card content |
|-----------|----------------|--------------|
| **Scale** | Segment with the **highest** `net_pl_per_1000` among those passing the 10k threshold | "Scale {segment}" + rate + mailing volume + expected impact (`rate × mailed`) |
| **Pause** | Segment with the **lowest (most negative)** `net_pl_per_1000` among those passing the 10k threshold | "Pause {segment}" + rate + mailing volume + avoidable loss (`|rate| × mailed`) |
| **Gather more evidence** (fallback) | Attractive rate but `mailed < 10,000` (evidence too thin to act on), or material `Unknown`-channel share | "Gather more evidence on {segment}" + rate + actual (below-threshold) volume |

### 4.3 Selection policy (locked)

1. Build candidates: per-segment performance in the current filter context, qualifying
   segments only (named + ≥ 10,000 mailed after filters).
2. Pick **Scale** = best rate; **Pause** = worst rate.
3. If no qualifying pause candidate exists (everything is profitable), substitute
   **Gather more evidence** for the second card.
4. Order the two cards by financial impact (`|rate| × mailed`) — biggest impact first.
5. Each card carries an evidence line (e.g., "ranked #1 of 12 qualifying segments, Aug vs Jul").
6. **Insufficient coverage** (filters leave nothing qualifying): the panel states the
   reason explicitly and shows no recommendations. It never fabricates actions.

### 4.4 Why this satisfies "both the rate and its mailing volume"

Every action card displays the rate (`net_pl_per_1000`) **and** the mailing volume it
was computed on — the brief's explicit requirement. Rate without volume would let a
500-piece test look like a winner; volume without rate would let a huge loss-maker look
important. The 10k threshold backs this up by keeping thin evidence out of the
Scale/Pause picks.

---

## 5. How the metrics were checked (validation pass)

| # | Check | Method |
|---|-------|--------|
| 1 | **Totals tie-out** | With all filters cleared, `SUM(mailed)` and `SUM(net_pl)` equal the raw workbook sums — including rows without a catalog match. Automated in `tests/test_metrics.py`. |
| 2 | **Ratio-of-sums** | Manual recalculation of `net_pl_per_1000` for 2–3 segments in Excel against the dashboard output. |
| 3 | **Threshold behaviour** | Cross-check qualifying segments per month against independent profiling (Apr: 10, May: 9, Jun: 7, Jul: 13, Aug: 23 segments ≥ 10k mailed). |
| 4 | **Join integrity** | Campaign Response joins 1:1 on `record_id` (3,835 = 3,835, zero orphans). Catalog: exactly one unmatched `offer_code` (`HAR-M-ML118`), handled via left join. |
| 5 | **Data-quality flags** | 444 rows with blank/zero `predicted_pl` (excluded from headline by design); brand case variants merged with a visible note; `Unknown` channel preserved. |
| 6 | **Action reproducibility** | Every number on an action card recomputes from the on-screen segment table. |

---

## 6. Quick data profile (reference)

- Source rows: 3,835 (Campaign Results) / 3,835 (Campaign Response, 1:1) / 717 (Offer Catalog)
- Period: 2026-04-01 → 2026-08-31 (5 months)
- Segments: 575 distinct labels; 7–23 per month clear the 10k threshold
- `list_source` values: Internal, No category, External, Multis, Coops
- Rows with `unknown_orders > 0`: 186
- Unmatched catalog key: `HAR-M-ML118` (42,204 mailed — stays in unfiltered totals)


---

## 7. How the AI assistant retrieves metrics

The assistant is bound to the same metric definitions as the dashboard by
construction:

- **Read-only tool layer.** The assistant's only path to data is
  `assistant/tools.py`, which wraps the functions in `src/metrics.py` used by
  the dashboard panels (`get_kpis`, `get_month_trend`, `get_segment_rankings`,
  `get_list_source_performance`, `get_channel_breakdown`, `get_recommendations`,
  `get_coverage`, `compare_data_runs`). It cannot compute or invent numbers.
- **Tool transparency.** Every answer shows each tool call in an expandable
  row: the function name, its parameters and its returned data — the brief's
  "show the tool call or query, its parameters and its returned data".
- **Filter carry-forward.** Tool calls receive the dashboard's active filter
  object; follow-ups keep those filters unless the user explicitly changes
  them. A filter change during a streaming answer is preserved: the answer
  completes with its original filters and a hint line is appended
  ("Filters changed while answering …") so the context is never silently
  wrong.
- **Answer requirements.** Each turn has a heading, states its period and
  filters, shows rate AND mailing volume together, and says so explicitly when
  coverage is insufficient.
- **Data refresh.** `compare_data_runs` diffs the two most recent ingestion
  snapshots (written by every refresh) so "what changed" answers contain real
  before/after numbers.

`tests/test_tools.py` verifies: tools tie out to `metrics.py`, filters carry
into tool calls, the agent dispatches tools and extracts headings, and
mid-response filter changes are logged as hints.
