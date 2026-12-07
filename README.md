# Kaya Procurement Specialist Agents (Track 03)

Suite of 3 chained procurement specialist agents (MCP servers + standalone Python) for Amber, Kaya's procurement orchestrator, demonstrated on a **480 V switchgear package**.

## Specialists
1. **Spec & Submittal Compliance** (`complies` / `deviates` / `missing` / `unclear`, citing both documents)
2. **Bid Leveling** (common scope, hidden exclusions, award recommendation)
3. **Delivery & Schedule Risk** (rank schedule-critical items, suggest mitigations)

## Setup
```bash
uv sync --all-extras
```

Create a `.env` file (ignored by git) with:
```env
GROQ_API_KEY=your_key_here
```

## Models Used
- **Step 1 (Spec & Submittal Compliance)**: `llama-3.1-8b-instant` (Groq)
- **Step 2 (Bid Leveling)**: `llama-3.3-70b-versatile` (Groq)
- **Step 3 (Delivery & Schedule Risk)**: `llama-3.1-8b-instant` (Groq)

## Cost & Latency (Per Run)
Logged automatically on every run to `logs/runs.jsonl`.
- *TBD after end-to-end specialist implementation.*

## Project Structure
- `src/kaya_procurement/schemas.py` — Shared Pydantic v2 schemas (`Source`, `Finding`, `RunMetrics`, `AgentResult`)
- `src/kaya_procurement/metrics.py` — Per-run cost & latency logger
- `src/kaya_procurement/servers/` — FastMCP specialist servers
- `tests/eval_fixtures/` — Evaluation fixtures for `pytest`
