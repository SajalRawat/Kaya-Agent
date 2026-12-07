"""MCP server for Specialist 1: Spec & Submittal Compliance."""

import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as MCPServer

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import AgentResult, Finding, Source
from kaya_procurement.servers._common import (
    EXPECTED_RUN_ERRORS,
    PROVIDER_NAME,
    ChatClient,
    TruncatedOutputError,
    build_metrics,
    call_groq_json,
    format_prior_result,
    load_document,
    parse_findings_list,
    parse_json_object,
)

DEFAULT_MODEL_NAME = "openai/gpt-oss-20b"
DEFAULT_BATCH_SIZE = 4
VALID_STATUSES: tuple[str, ...] = ("complies", "deviates", "missing", "unclear")

mcp = MCPServer("spec-compliance-specialist")


class ComplianceSummary(BaseModel):
    """Counts of compliance findings by status."""

    complies: int = 0
    deviates: int = 0
    missing: int = 0
    unclear: int = 0


class ComplianceData(BaseModel):
    """Structured compliance payload returned inside AgentResult.data."""

    spec_path: str
    submittal_path: str
    total_requirements: int = 0
    summary: ComplianceSummary = Field(default_factory=ComplianceSummary)
    error: str | None = None


def _extract_requirements(spec_raw: str) -> list[dict[str, str]]:
    """Extract discrete bullet/numbered requirements from a markdown specification."""
    reqs: list[dict[str, str]] = []
    current_section = "General"
    for idx, raw_line in enumerate(spec_raw.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            current_section = re.sub(r"^#+\s*(?:\d+\.\s*)?", "", stripped).strip() or "General"
            continue
        bullet_match = re.match(r"^(?:[-*]|\d+\.)\s+(.*)$", stripped)
        if bullet_match:
            reqs.append(
                {
                    "req_id": f"REQ-{len(reqs) + 1:03d}",
                    "section": current_section,
                    "line": f"L{idx}",
                    "text": bullet_match.group(1).strip(),
                }
            )
    if not reqs:
        for idx, raw_line in enumerate(spec_raw.splitlines(), start=1):
            stripped = raw_line.strip()
            if stripped and not stripped.startswith("#"):
                reqs.append(
                    {
                        "req_id": f"REQ-{len(reqs) + 1:03d}",
                        "section": "General",
                        "line": f"L{idx}",
                        "text": stripped,
                    }
                )
    return reqs


def _build_messages(
    spec_name: str,
    spec_indexed: str,
    submittal_name: str,
    submittal_indexed: str,
    batch_reqs: list[dict[str, str]] | None = None,
    prior_summary: str | None = None,
) -> list[dict[str, str]]:
    """Build the system and user messages for compliance extraction and comparison."""
    system_prompt = (
        "You are a procurement Spec & Submittal Compliance specialist.\n"
        "Compare every discrete technical and commercial requirement in the project "
        "specification against the vendor submittal.\n"
        "Return ONLY valid JSON with a single top-level key \"findings\" containing a list "
        "of objects. Each object MUST have:\n"
        "- \"id\": short identifier such as \"REQ-001\"\n"
        "- \"category\": requirement category (e.g. \"Electrical Ratings\", \"Enclosure\")\n"
        "- \"status\": one of:\n"
        "  - \"complies\": submittal explicitly meets the requirement\n"
        "  - \"deviates\": submittal explicitly states a different/lower value or non-compliant specification\n"
        "  - \"missing\": submittal omits the requirement completely\n"
        "  - \"unclear\": submittal mentions the topic with vague, conditional, or unconfirmed wording "
        "(e.g. \"TBD\", \"to be determined\", \"per standard\", \"optional upon request\")\n"
        "- \"summary\": concise comparison explaining why it complies, deviates, is missing, or is unclear\n"
        "- \"confidence\": float in [0.0, 1.0]\n"
        "- \"sources\": non-empty list of objects with \"document\", \"location\", and \"excerpt\"\n\n"
        "Citation rules:\n"
        "- Cite BOTH the specification and the submittal whenever possible.\n"
        "- For \"missing\" items, cite the specification requirement and the submittal section or "
        "table of contents where the item is omitted.\n"
        "- Use exact document names provided and line/section references (e.g. \"Section 2.1 (L12)\").\n\n"
        "Confidence & status rules:\n"
        "- 0.90-1.00 (\"complies\" / \"deviates\" / \"missing\"): explicit match, explicit numerical/standard "
        "mismatch, or clear omission.\n"
        "- 0.75-0.89: clear determination with minor paraphrasing.\n"
        "- < 0.75 (\"unclear\"): ALWAYS use \"unclear\" (never \"complies\", \"deviates\", or \"missing\") "
        "whenever the submittal mentions the topic with vague, conditional, or unconfirmed wording — such as "
        "\"TBD\", \"to be determined\", \"per standard\", or \"optional upon request\". Use \"missing\" ONLY "
        "when the submittal omits the topic completely."
    )
    prior_block = (
        f"\n\nPrior Specialist Context:\n---\n{prior_summary}\n---"
        if prior_summary
        else ""
    )
    batch_block = ""
    if batch_reqs:
        req_lines = "\n".join(
            f"- {r['req_id']} ({r['section']}, {r['line']}): {r['text']}" for r in batch_reqs
        )
        batch_block = (
            "\n\nEvaluate ONLY these requirements (use the exact REQ-xxx id for each):\n"
            f"{req_lines}"
        )
    user_prompt = (
        f"Specification Document ({spec_name}):\n"
        f"---\n{spec_indexed}\n---\n\n"
        f"Vendor Submittal Document ({submittal_name}):\n"
        f"---\n{submittal_indexed}\n---{prior_block}{batch_block}\n\n"
        "Return one finding per listed requirement."
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _get_model_name() -> str:
    """Resolve the Groq model name after environment variables are loaded."""
    return os.getenv("SPEC_COMPLIANCE_MODEL", DEFAULT_MODEL_NAME)


def _parse_findings(
    raw_content: str,
    doc_texts: dict[str, str],
    spec_name: str,
    submittal_name: str,
) -> list[Finding]:
    """Parse and validate LLM JSON output into Finding objects."""
    payload = parse_json_object(raw_content)
    return parse_findings_list(
        payload.get("findings"),
        VALID_STATUSES,
        default_prefix="REQ",
        required_docs={spec_name, submittal_name},
        doc_texts=doc_texts,
    )


def _summarize_findings(findings: list[Finding]) -> ComplianceSummary:
    """Count findings per compliance status."""
    counts = {"complies": 0, "deviates": 0, "missing": 0, "unclear": 0}
    for finding in findings:
        if finding.status in counts:
            counts[finding.status] += 1
    return ComplianceSummary(**counts)


def _compute_overall_confidence(findings: list[Finding]) -> float:
    """Compute conservative overall confidence across all findings."""
    if not findings:
        return 0.0
    return round(min(f.confidence for f in findings), 4)


def _not_evaluated_finding(req: dict[str, str], spec_name: str) -> Finding:
    """Construct a deterministic fallback Finding when a requirement was not evaluated."""
    return Finding(
        id=req["req_id"],
        category=req["section"] or "General",
        status="unclear",
        summary=f"Not evaluated: {req['text']}",
        confidence=0.0,
        sources=[Source(document=spec_name, location=req["line"], excerpt=req["text"])],
    )


def _apply_coverage_invariant(
    requirements: list[dict[str, str]],
    batch_findings: list[Finding],
    spec_name: str,
) -> list[Finding]:
    """Ensure exactly one Finding per extracted requirement in order."""
    by_id: dict[str, Finding] = {}
    unmatched: list[Finding] = []
    req_ids = {r["req_id"] for r in requirements}
    for f in batch_findings:
        if f.id in req_ids and f.id not in by_id:
            by_id[f.id] = f
        elif f.id not in req_ids:
            unmatched.append(f)

    ordered: list[Finding] = []
    unmatched_iter = iter(unmatched)
    for req in requirements:
        if req["req_id"] in by_id:
            ordered.append(by_id[req["req_id"]])
        else:
            fallback = next(unmatched_iter, None)
            if fallback is not None:
                ordered.append(fallback.model_copy(update={"id": req["req_id"]}))
            else:
                ordered.append(_not_evaluated_finding(req, spec_name))
    return ordered


def run_compliance_check(
    spec_path: str,
    submittal_path: str,
    *,
    prior_result: AgentResult[Any] | dict[str, Any] | None = None,
    client: ChatClient | None = None,
    logger: RunLogger | None = None,
) -> AgentResult[ComplianceData]:
    """Run Spec & Submittal Compliance analysis in batches with coverage guarantee."""
    load_dotenv()
    model_name = _get_model_name()
    run_logger = logger or RunLogger()
    spec_file = Path(spec_path)
    submittal_file = Path(submittal_path)

    findings: list[Finding] = []
    error_message: str | None = None
    batch_size = max(1, int(os.getenv("SPEC_COMPLIANCE_BATCH_SIZE", str(DEFAULT_BATCH_SIZE))))

    with run_logger.track(model_name, provider=PROVIDER_NAME) as state:
        try:
            if not spec_file.is_file():
                raise FileNotFoundError(f"Specification file not found: {spec_path}")
            if not submittal_file.is_file():
                raise FileNotFoundError(f"Submittal file not found: {submittal_path}")

            spec_raw, spec_indexed = load_document(spec_file)
            submittal_raw, submittal_indexed = load_document(submittal_file)
            doc_texts = {
                spec_file.name: spec_raw,
                submittal_file.name: submittal_raw,
            }
            requirements = _extract_requirements(spec_raw)
            prior_summary = format_prior_result(prior_result)

            batch_errors: list[str] = []
            for start in range(0, len(requirements), batch_size):
                batch_reqs = requirements[start : start + batch_size]
                messages = _build_messages(
                    spec_name=spec_file.name,
                    spec_indexed=spec_indexed,
                    submittal_name=submittal_file.name,
                    submittal_indexed=submittal_indexed,
                    batch_reqs=batch_reqs,
                    prior_summary=prior_summary,
                )
                try:
                    content = call_groq_json(model_name, messages, state, client=client)
                    parsed = _parse_findings(content, doc_texts, spec_file.name, submittal_file.name)
                except (TruncatedOutputError, *EXPECTED_RUN_ERRORS) as exc:
                    if isinstance(exc, RuntimeError) and "GROQ_API_KEY" in str(exc):
                        raise
                    batch_errors.append(str(exc))
                    parsed = []
                findings.extend(_apply_coverage_invariant(batch_reqs, parsed, spec_file.name))

            if batch_errors:
                error_message = "; ".join(batch_errors)
        except EXPECTED_RUN_ERRORS as exc:
            error_message = str(exc)

    metrics = build_metrics(model_name, state)

    overall_confidence = 0.0 if error_message else _compute_overall_confidence(findings)
    data = ComplianceData(
        spec_path=spec_path,
        submittal_path=submittal_path,
        total_requirements=len(findings),
        summary=_summarize_findings(findings),
        error=error_message,
    )
    result = AgentResult[ComplianceData](
        specialist="spec_compliance",
        confidence=overall_confidence,
        findings=findings,
        data=data,
        metrics=metrics,
    )
    run_logger.log(
        specialist=result.specialist,
        metrics=result.metrics,
        review_status=result.review_status,
    )
    return result


@mcp.tool()
def check_spec_compliance(
    spec_path: str,
    submittal_path: str,
    prior_result: dict[str, Any] | None = None,
) -> dict:
    """Compare a vendor submittal against a project specification.

    Returns an AgentResult dictionary with per-requirement compliance findings
    (`complies`, `deviates`, `missing`, `unclear`), document citations, confidence
    scores, human-review status, and run metrics.
    """
    return run_compliance_check(
        spec_path,
        submittal_path,
        prior_result=prior_result,
    ).model_dump()


if __name__ == "__main__":
    mcp.run()
