# Spec & Submittal Compliance Specialist — Implementation Plan

## 1. Scope & File Layout
- **Specialist MCP Server**: `src/kaya_procurement/servers/spec_compliance.py` (`check_spec_compliance(spec_path, submittal_path)`)
- **Shared Schemas & Telemetry**:
  - `src/kaya_procurement/schemas.py` (`Source`, `Finding`, `RunMetrics`, `AgentResult`, `CONFIDENCE_THRESHOLD = 0.75`)
  - `src/kaya_procurement/metrics.py` (`RunLogger`, `estimate_cost_usd` — updated to include `provider` in `RunLogger` output)
- **Eval Fixtures & Tests**:
  - `tests/eval_fixtures/` — 5+ spec/submittal pairs with expected output JSONs (fixtures used by tests only; never imported or referenced by the specialist)
  - `tests/test_spec_compliance.py` — `pytest` suite validating schema contracts, citations, confidence thresholds, and eval cases

---

## 2. Inputs
The MCP tool `check_spec_compliance(spec_path: str, submittal_path: str) -> dict` accepts:
- `spec_path`: Path to the project specification document (Markdown / plain text).
- `submittal_path`: Path to the vendor submittal document (Markdown / plain text).

Both files are read as UTF-8 text. If a file is missing or unreadable, the specialist returns a valid `AgentResult` with `confidence=0.0`, `review_status="needs_human_review"`, and an error detail in `data` (never crashing with an unhandled exception).

---

## 3. Pipeline Steps

1. **Document Loading & Section Indexing (Deterministic Python)**
   - Read `spec_path` and `submittal_path`.
   - Annotate each document with line numbers and section headings so the model can produce verifiable `Source(document, location, excerpt)` citations.

2. **Requirement Extraction & Compliance Comparison (LLM)**
   - Read `GROQ_API_KEY` from environment variables (`os.getenv("GROQ_API_KEY")`, loaded via `python-dotenv` if `.env` is present; never hardcoded).
   - Call Groq (`openai/gpt-oss-20b`, overridable via `SPEC_COMPLIANCE_MODEL`) with JSON mode (`response_format={"type": "json_object"}`) to:
     - Extract every discrete requirement from the specification.
     - Compare each requirement against the vendor submittal.
     - Classify each item as `complies`, `deviates`, `missing`, or `unclear`.
     - Produce a `Finding` per requirement with `sources` citing **both** the specification and the submittal (for `missing` items, cite the spec requirement and the submittal's scope/table of contents or nearest section showing the omission).

3. **Validation & Post-Processing (Deterministic Python + Pydantic v2)**
   - Validate the parsed response into `ComplianceData` (summary counts by status, document paths) and `list[Finding]`.
   - Enforce that every `Finding` has at least one `Source` (`document`, `location`, and `excerpt` when available).
   - Compute overall `confidence` from finding confidences (see Section 5).
   - Build `AgentResult[ComplianceData]`, whose `@model_validator` automatically sets `review_status = "needs_human_review"` whenever `confidence < 0.75` or any finding has `confidence < 0.75`.

4. **Telemetry & Logging (`RunLogger`)**
   - Capture `provider="groq"`, `model`, `input_tokens`, `output_tokens`, `cost_usd`, and `latency_ms` in `RunMetrics`.
   - Append the record (including `provider`) to `logs/runs.jsonl`.

---

## 4. Model Assignment

| Component | Model / Runtime | Responsibility |
| :--- | :--- | :--- |
| Document loading, line/section indexing | Python (deterministic) | Read files, attach section/line metadata |
| Requirement extraction, comparison, classification, citation, & per-finding confidence | `openai/gpt-oss-20b` (Groq) | Produce structured `findings` (`complies` / `deviates` / `missing` / `unclear`) with `Source` citations and confidence scores |
| Schema validation, threshold check, & logging | Python + Pydantic v2 | Enforce `AgentResult` contract, `CONFIDENCE_THRESHOLD` (`0.75`), and log run metrics with `provider` |

---

## 5. Confidence Rules
- **Threshold**: `CONFIDENCE_THRESHOLD = 0.75` (defined in `kaya_procurement.schemas`).
- **Per-Finding Confidence (`0.0` – `1.0`)**:
  - `0.90 – 1.00`: Explicit match (`complies`), explicit specification mismatch (`deviates`), or clear omission (`missing`) backed by direct document citations.
  - `0.75 – 0.89`: Clear determination with minor paraphrasing or indirect section mapping.
  - `< 0.75`: Ambiguous, contradictory, or incomplete language (`unclear`), or weak/uncertain evidence.
- **Overall Confidence & Review Status**:
  - Overall `confidence` is computed conservatively (e.g., `round(min(f.confidence for f in findings), 4)`, or `0.0` if `findings` is empty).
  - `AgentResult` sets `review_status = "needs_human_review"` if `confidence < 0.75` or any individual `Finding.confidence < 0.75`; otherwise `"approved"`.

---

## 6. Evaluation Set (`tests/eval_fixtures/`)
At least 5 fixture pairs (`spec.md` + `submittal.md` + `expected.json`) covering:
1. **Full Compliance**: All spec requirements satisfied (`approved`).
2. **Planted Deviations**: Intentional mismatches (e.g., lower kAIC interrupting rating, wrong NEMA enclosure, aluminum vs. copper bus).
3. **Missing Items**: Required deliverables/features omitted from submittal (e.g., seismic certification, arc-flash relay, factory witness test).
4. **Unclear / Ambiguous Submittal**: Vague "per standard" / "TBD" responses yielding `unclear` findings with `confidence < 0.75` and `needs_human_review`.
5. **Mixed Realistic Package**: Combination of `complies`, `deviates`, `missing`, and `unclear` items.
