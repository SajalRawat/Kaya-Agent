# Kaya Procurement Specialist Agents (Track 03)

Suite of 3 chained procurement specialist agents (FastMCP servers + standalone Python) for Amber, Kaya's procurement orchestrator, demonstrated on a **480 V switchgear package**.

## Specialists
1. **Spec & Submittal Compliance** (`check_spec_compliance` — `complies` / `deviates` / `missing` / `unclear`, citing both documents)
2. **Bid Leveling** (`level_bids` — common scope normalization, hidden exclusions, award recommendation)
3. **Delivery & Schedule Risk** (`assess_schedule_risk` — rank schedule-critical items against target ARO, suggest mitigations)

Every specialist returns a standardized `AgentResult` (`specialist`, `review_status`, `confidence`, `findings`, `data`, `metrics`) with verifiable `Source(document, location, excerpt)` citations and automatic `needs_human_review` escalation whenever `confidence < 0.75`.

## Setup
```bash
uv sync --all-extras
```

Create a `.env` file (ignored by git) with:
```env
GROQ_API_KEY=your_key_here
```

## Quickstart: Full-Chain Demo & Tests
Run the end-to-end 3-specialist chain on the 480 V switchgear package ([data/switchgear_480v/](data/switchgear_480v/)):
```bash
uv run python demo.py
```

Run the test suite:
```bash
uv run pytest -v
```

Launch any specialist as an MCP server over stdio:
```bash
uv run python -m kaya_procurement.servers.spec_compliance
uv run python -m kaya_procurement.servers.bid_leveling
uv run python -m kaya_procurement.servers.schedule_risk
```

## Models Used (Groq)
- **Step 1 — Spec & Submittal Compliance**: `openai/gpt-oss-20b` (overridable via `SPEC_COMPLIANCE_MODEL`)
- **Step 2 — Bid Leveling**: `openai/gpt-oss-120b` (overridable via `BID_LEVELING_MODEL`)
- **Step 3 — Delivery & Schedule Risk**: `openai/gpt-oss-20b` (overridable via `SCHEDULE_RISK_MODEL`)

## Real Cost & Latency (From `logs/runs.jsonl`)
Logged automatically on every run to `logs/runs.jsonl` (aggregated across 16 successful live Groq runs):

| Specialist | Model | Runs | Avg Cost (USD) | Cost Range (USD) | Avg Latency (ms) | Latency Range (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Spec & Submittal Compliance** | `openai/gpt-oss-20b` | 9 | \$0.000552 | \$0.000356 – \$0.000683 | 4,132.52 | 2,069.26 – 10,370.32 |
| **Bid Leveling** | `openai/gpt-oss-120b` | 3 | \$0.002055 | \$0.001811 – \$0.002217 | 6,221.88 | 5,362.06 – 6,768.06 |
| **Delivery & Schedule Risk** | `openai/gpt-oss-20b` | 4 | \$0.000676 | \$0.000480 – \$0.000748 | 16,399.14 | 2,528.28 – 27,128.08 |
| **Full 3-Agent Chain (Sum of Avgs)** | — | — | **\$0.003283** | — | **26,753.54** | — |

> **Note:** Higher max latencies on `spec_compliance` (`10,370.32 ms`) and `schedule_risk` (`27,128.08 ms`) reflect automatic Groq SDK `429` rate-limit backoff retries during back-to-back runs; unthrottled single runs complete in ~`2.1–3.3 s` (`spec_compliance`), ~`5.4–6.8 s` (`bid_leveling`), and ~`2.5 s` (`schedule_risk`), or ~`11.2 s` total end-to-end.

## Project Structure
- `src/kaya_procurement/schemas.py` — Shared Pydantic v2 schemas (`Source`, `Finding`, `RunMetrics`, `AgentResult`, `CONFIDENCE_THRESHOLD = 0.75`)
- `src/kaya_procurement/metrics.py` — Per-run cost & latency logger (`RunLogger`, `estimate_cost_usd`)
- `src/kaya_procurement/servers/spec_compliance.py` — FastMCP server for Specialist 1
- `src/kaya_procurement/servers/bid_leveling.py` — FastMCP server for Specialist 2
- `src/kaya_procurement/servers/schedule_risk.py` — FastMCP server for Specialist 3
- `data/switchgear_480v/` — 480 V switchgear specification and 3 vendor bid/submittal documents
- `demo.py` — Full-chain 3-specialist demo script
- `tests/` — `pytest` unit tests & evaluation fixtures
