"""MCP server for Specialist 1: Spec & Submittal Compliance."""

import json
import os
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as MCPServer

from kaya_procurement.metrics import RunLogger, estimate_cost_usd
from kaya_procurement.schemas import (
    CONFIDENCE_THRESHOLD,
    AgentResult,
    Finding,
    RunMetrics,
    Source,
)

PROVIDER_NAME = "groq"
MODEL_NAME = os.getenv("SPEC_COMPLIANCE_MODEL", "openai/gpt-oss-20b")
VALID_STATUSES: tuple[str, ...] = ("complies", "deviates", "missing", "unclear")
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)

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


def _load_indexed_document(path: Path) -> str:
    """Read a UTF-8 document and prefix each line with its 1-based line number."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    return "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))


def _build_messages(
    spec_name: str,
    spec_indexed: str,
    submittal_name: str,
    submittal_indexed: str,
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
        "- \"status\": one of \"complies\", \"deviates\", \"missing\", \"unclear\"\n"
        "- \"summary\": concise comparison explaining why it complies, deviates, is missing, or is unclear\n"
        "- \"confidence\": float in [0.0, 1.0]\n"
        "- \"sources\": non-empty list of objects with \"document\", \"location\", and \"excerpt\"\n\n"
        "Citation rules:\n"
        "- Cite BOTH the specification and the submittal whenever possible.\n"
        "- For \"missing\" items, cite the specification requirement and the submittal section or "
        "table of contents where the item is omitted.\n"
        "- Use exact document names provided and line/section references (e.g. \"Section 2.1 (L12)\").\n\n"
        "Confidence rules:\n"
        "- 0.90-1.00: explicit match, explicit numerical/standard mismatch, or clear omission.\n"
        "- 0.75-0.89: clear determination with minor paraphrasing.\n"
        "- < 0.75: ambiguous, vague (\"TBD\", \"per standard\"), or conflicting information (\"unclear\")."
    )
    user_prompt = (
        f"Specification Document ({spec_name}):\n"
        f"---\n{spec_indexed}\n---\n\n"
        f"Vendor Submittal Document ({submittal_name}):\n"
        f"---\n{submittal_indexed}\n---\n\n"
        "Extract every requirement from the specification and evaluate the submittal."
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    load_dotenv()
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def _parse_findings(raw_content: str) -> list[Finding]:
    """Parse and validate LLM JSON output into Finding objects."""
    payload = json.loads(raw_content)
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        raise ValueError("LLM response JSON must contain a 'findings' list.")

    findings: list[Finding] = []
    for idx, item in enumerate(raw_findings, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Finding #{idx} must be a JSON object.")

        status_raw = str(item.get("status", "unclear")).strip().lower()
        status: Literal["complies", "deviates", "missing", "unclear"]
        if status_raw in VALID_STATUSES:
            status = status_raw  # type: ignore[assignment]
        else:
            status = "unclear"

        confidence = float(item.get("confidence", 0.0))
        confidence = max(0.0, min(1.0, confidence))
        if status == "unclear" and confidence >= CONFIDENCE_THRESHOLD:
            confidence = UNCLEAR_CONFIDENCE_CAP

        raw_sources = item.get("sources") or []
        sources = [Source.model_validate(s) for s in raw_sources]

        findings.append(
            Finding(
                id=str(item.get("id") or f"REQ-{idx:03d}"),
                category=str(item.get("category") or "General"),
                status=status,
                summary=str(item.get("summary") or "No summary provided."),
                confidence=round(confidence, 4),
                sources=sources,
            )
        )
    return findings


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


def run_compliance_check(
    spec_path: str,
    submittal_path: str,
    *,
    client: Any | None = None,
    logger: RunLogger | None = None,
) -> AgentResult[ComplianceData]:
    """Run Spec & Submittal Compliance analysis and log run metrics."""
    run_logger = logger or RunLogger()
    spec_file = Path(spec_path)
    submittal_file = Path(submittal_path)

    findings: list[Finding] = []
    error_message: str | None = None
    input_tokens = 0
    output_tokens = 0

    with run_logger.track(MODEL_NAME, provider=PROVIDER_NAME) as state:
        try:
            if not spec_file.is_file():
                raise FileNotFoundError(f"Specification file not found: {spec_path}")
            if not submittal_file.is_file():
                raise FileNotFoundError(f"Submittal file not found: {submittal_path}")

            spec_indexed = _load_indexed_document(spec_file)
            submittal_indexed = _load_indexed_document(submittal_file)
            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=spec_indexed,
                submittal_name=submittal_file.name,
                submittal_indexed=submittal_indexed,
            )

            groq_client = client if client is not None else _get_groq_client()
            response = groq_client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                temperature=0.0,
                response_format={"type": "json_object"},
            )

            usage = getattr(response, "usage", None)
            if usage is not None:
                input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)

            content = response.choices[0].message.content or "{}"
            findings = _parse_findings(content)
        except Exception as exc:
            error_message = str(exc)

    metrics = RunMetrics(
        provider=PROVIDER_NAME,
        model=MODEL_NAME,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost_usd(MODEL_NAME, input_tokens, output_tokens),
        latency_ms=float(state["latency_ms"]),
    )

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
def check_spec_compliance(spec_path: str, submittal_path: str) -> dict:
    """Compare a vendor submittal against a project specification.

    Returns an AgentResult dictionary with per-requirement compliance findings
    (`complies`, `deviates`, `missing`, `unclear`), document citations, confidence
    scores, human-review status, and run metrics.
    """
    return run_compliance_check(spec_path, submittal_path).model_dump()


if __name__ == "__main__":
    mcp.run()
