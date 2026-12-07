# Kaya Procurement Specialist Agents (Track 03)

Suite of 3 chained procurement specialist agents (FastMCP servers + standalone Python) for Amber, Kaya's procurement orchestrator.

## Specialists

1. **Spec & Submittal Compliance** (`check_spec_compliance` in [spec_compliance.py](src/kaya_procurement/servers/spec_compliance.py)):
   - Extracts discrete requirements from a project specification and evaluates a vendor submittal in small batches (`DEFAULT_BATCH_SIZE = 4`), enforcing a 1:1 coverage invariant (`Not evaluated:` fallback if truncated or omitted).
   - Classifies each requirement as `complies`, `deviates`, `missing`, or `unclear` with whitespace-normalized quote verification and Decimal/standard-designation grounding.
2. **Bid Leveling** (`level_bids` in [bid_leveling.py](src/kaya_procurement/servers/bid_leveling.py)):
   - Accepts the compliance `AgentResult` directly and compares multiple vendor bids on a common scope.
   - Extracts sourced `base_price_usd` and `PriceAdder` items; unquoted adders are marked `"unpriced"` (never estimated) and trigger `needs_human_review`. Computes `normalized_price_usd` and `leveling_formula` in Python code.
3. **Delivery & Schedule Risk** (`assess_schedule_risk` in [schedule_risk.py](src/kaya_procurement/servers/schedule_risk.py)):
   - Accepts the bid leveling `AgentResult` directly, ranks schedule-critical items against `target_on_site_weeks` ARO, and proposes mitigations.

Every specialist returns a standardized `AgentResult` ([schemas.py](src/kaya_procurement/schemas.py)) with `Source(document, location, excerpt)` citations, automatic `needs_human_review` escalation when `confidence < 0.75` (`CONFIDENCE_THRESHOLD`), and per-run telemetry logged to `logs/runs.jsonl`.

## Architecture

```mermaid
flowchart LR
    O["Amber / Orchestrator<br/>(or demo.py)"] -->|stdio MCP / AgentResult| S1["1. Spec Compliance<br/>check_spec_compliance"]
    S1 -->|AgentResult| S2["2. Bid Leveling<br/>level_bids"]
    S2 -->|AgentResult| S3["3. Schedule Risk<br/>assess_schedule_risk"]

    subgraph Core["Shared Core (_common.py, schemas.py, metrics.py)"]
        G["Quote & Decimal/Standard Grounding<br/>+ Code-Computed Totals"]
        T["Shared TPM Limiter + Retry-After<br/>+ Gemini Fallback"]
        L["RunLogger -> logs/runs.jsonl"]
    end

    S1 --> Core
    S2 --> Core
    S3 --> Core
```

## Setup

Using `uv`:
```bash
uv sync --all-extras
```

Or using standard `venv` + `pip` (Python >= 3.11):
```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Create a `.env` file (ignored by git) with:
```env
GROQ_API_KEY=your_key_here
# Optional fallback provider when Groq is rate-limited or unavailable:
# GEMINI_API_KEY=your_gemini_key_here
```

## Running the Servers, Demo, Tests & Eval

Run the end-to-end 3-specialist chain on the 480 V switchgear package ([data/switchgear_480v/](data/switchgear_480v/)):
```bash
python demo.py
```

Run the `pytest` suite (offline deterministic tests; add `-m live` to include live API smoke tests):
```bash
pytest -v
```

Launch each specialist as an MCP server over stdio:
```bash
python -m kaya_procurement.servers.spec_compliance
python -m kaya_procurement.servers.bid_leveling
python -m kaya_procurement.servers.schedule_risk
```

See [mcp_config.example.json](mcp_config.example.json) for an MCP client configuration connecting an orchestrator to all three stdio servers (if your MCP client does not run inside the activated `.venv`, set `"command"` to `.venv/Scripts/python.exe` on Windows or `.venv/bin/python` on macOS/Linux).

Run the real-model evaluation harness:
```bash
python eval/run_eval.py
python eval/run_eval.py --held-out
```

## Models Used

| Specialist | Default Model | Env Override | Fallback (when `GEMINI_API_KEY` set) |
| :--- | :--- | :--- | :--- |
| **Spec & Submittal Compliance** | `openai/gpt-oss-20b` | `SPEC_COMPLIANCE_MODEL` | `gemini-2.5-flash` (`GEMINI_FALLBACK_MODEL`) |
| **Bid Leveling** | `openai/gpt-oss-120b` | `BID_LEVELING_MODEL` | `gemini-2.5-flash` (`GEMINI_FALLBACK_MODEL`) |
| **Delivery & Schedule Risk** | `qwen/qwen3.8-27b` | `SCHEDULE_RISK_MODEL` | `gemini-2.5-flash` (`GEMINI_FALLBACK_MODEL`) |

## Real Cost & Latency (From `logs/runs.jsonl`)

Aggregated across 54 successful live Groq runs (out of 79 total logged runs in `logs/runs.jsonl`):

| Specialist | Model | Successful Runs | Avg Cost (USD) | Cost Range (USD) | Avg Latency (ms) | Latency Range (ms) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Spec & Submittal Compliance** | `openai/gpt-oss-20b` | 28 | \$0.000809 | \$0.000356 – \$0.001096 | 24,859.40 | 2,069.26 – 56,593.93 |
| **Bid Leveling** | `openai/gpt-oss-120b` | 18 | \$0.001977 | \$0.001615 – \$0.002276 | 11,927.28 | 5,362.06 – 61,446.73 |
| **Delivery & Schedule Risk** | `qwen/qwen3.8-27b` | 1 | \$0.001378 | \$0.001378 – \$0.001378 | 3,349.52 | 3,349.52 – 3,349.52 |
| **Delivery & Schedule Risk** *(historical)* | `openai/gpt-oss-20b` | 7 | \$0.000696 | \$0.000480 – \$0.000852 | 10,858.29 | 2,528.28 – 27,128.08 |

> **Note:** Higher latencies in `spec_compliance` (`~44–56 s`) reflect the shared 60s TPM limiter pacing across back-to-back batched runs during the 3x evaluation sweeps; unthrottled single runs complete in `2.1–5.2 s`.

## Evaluation Results

Full per-run tables, confusion matrices, and cost/latency breakdowns are saved in [eval/results.md](eval/results.md).

- **Run 1 (Baseline, 3 dev scenarios, 9 runs)**:
  - Compliance Precision/Recall: `complies` 100.00% / 84.62%, `deviates` 100.00% / 72.73%, `missing` N/A / 0.00%, `unclear` 0.00% / N/A (4 requirements truncated at 2048 tokens).
  - Hidden Exclusions Found: `10/10` | Schedule Traps #1: `2/3` (Transformer hit Groq 429) | Fabricated Items: `10` | Total Cost: `\$0.009968`.
- **Run 2 (Post-Step-2 Fixes, 3 dev scenarios x 3 repeats = 27 runs)**:
  - Compliance Precision/Recall: `complies` 100.00% / 82.05%, `deviates` 87.10% / 81.82%, `missing` N/A / 0.00%, `unclear` 0.00% / N/A (`0` silently dropped requirements; `12` unevaluated batch items cleanly flagged `Not evaluated`).
  - Hidden Exclusions Found: `5.33 (3.00–7.00) / 10` | Schedule Traps #1: `0.00 / 3` (`llama-3.3-70b-versatile` returned `404` on Groq) | **Fabricated Items: `0.00 (0.00–0.00)`** | Total Cost: `\$0.018883`.
- **Held-Out Evaluation (Step 3, 2 new scenarios x 3 repeats = 18 runs, no prompt changes)**:
  - Compliance Precision/Recall: `complies` 90.00% / 75.00%, `deviates` 100.00% / 54.17%, `unclear` 0.00% / N/A.
  - Hidden Exclusions Found: `3.33 (2.00–4.00) / 4` | Schedule Traps #1: `0.00 / 2` (`llama-3.3-70b-versatile` `404`) | **Fabricated Items: `0.00 (0.00–0.00)`** | Total Cost: `\$0.014707`.

## Limitations

- **Eval Run 2 & Held-Out `schedule_risk` note**: During Run 2 and Held-Out sweeps, `schedule_risk` used `llama-3.3-70b-versatile`, which returned `HTTP 404 Not Found` on Groq; the default has since been updated to `qwen/qwen3.8-27b` (active on Groq), or you can configure `GEMINI_API_KEY` for fallback.
- **Groq on-demand TPM limits (8,000 TPM)**: Back-to-back multi-scenario runs trigger the shared 60s TPM limiter (~45–56 s per multi-batch compliance run) and occasional `openai/gpt-oss-120b` failures.
- **Document formats**: Expects UTF-8 text/Markdown documents; `.pdf` files are rejected with a structured `needs_human_review` error because no PDF text extractor is bundled.

## Data Provenance

All 5 procurement scenarios (`switchgear_480v`, `transformer_2500kva`, `chiller_500ton`, and held-out `generator_1000kw`, `ups_500kva`) are derived from public IEEE, UL, NFPA, DOE, ASHRAE, AHRI, and UFGS/VA guide specifications. Full citations are documented in [data/PROVENANCE.md](data/PROVENANCE.md).
