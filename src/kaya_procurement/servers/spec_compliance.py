"""MCP server for Specialist 1: Spec & Submittal Compliance."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # pragma: no cover - fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as MCPServer

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import AgentResult, Finding
from kaya_procurement.servers._common import (
    EXPECTED_RUN_ERRORS,
    PROVIDER_NAME,
    ChatClient,
    build_metrics,
    call_groq_json,
    load_indexed_document,
    parse_findings_list,
)

DEFAULT_MODEL_NAME = "openai/gpt-oss-20b"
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


def _get_model_name() -> str:
    """Resolve the Groq model name after environment variables are loaded."""
    return os.getenv("SPEC_COMPLIANCE_MODEL", DEFAULT_MODEL_NAME)


def _parse_findings(
    raw_content: str,
    spec_name: str,
    submittal_name: str,
) -> list[Finding]:
    """Parse and validate LLM JSON output into Finding objects."""
    payload = json.loads(raw_content)
    return parse_findings_list(
        payload.get("findings"),
        VALID_STATUSES,
        default_prefix="REQ",
        required_docs={spec_name, submittal_name},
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


def run_compliance_check(
    spec_path: str,
    submittal_path: str,
    *,
    client: ChatClient | None = None,
    logger: RunLogger | None = None,
) -> AgentResult[ComplianceData]:
    """Run Spec & Submittal Compliance analysis and log run metrics."""
    load_dotenv()
    model_name = _get_model_name()
    run_logger = logger or RunLogger()
    spec_file = Path(spec_path)
    submittal_file = Path(submittal_path)

    findings: list[Finding] = []
    error_message: str | None = None

    with run_logger.track(model_name, provider=PROVIDER_NAME) as state:
        try:
            if not spec_file.is_file():
                raise FileNotFoundError(f"Specification file not found: {spec_path}")
            if not submittal_file.is_file():
                raise FileNotFoundError(f"Submittal file not found: {submittal_path}")

            spec_indexed = load_indexed_document(spec_file)
            submittal_indexed = load_indexed_document(submittal_file)
            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=spec_indexed,
                submittal_name=submittal_file.name,
                submittal_indexed=submittal_indexed,
            )

            content = call_groq_json(model_name, messages, state, client=client)
            findings = _parse_findings(content, spec_file.name, submittal_file.name)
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
def check_spec_compliance(spec_path: str, submittal_path: str) -> dict:
    """Compare a vendor submittal against a project specification.

    Returns an AgentResult dictionary with per-requirement compliance findings
    (`complies`, `deviates`, `missing`, `unclear`), document citations, confidence
    scores, human-review status, and run metrics.
    """
    return run_compliance_check(spec_path, submittal_path).model_dump()


if __name__ == "__main__":
    mcp.run()
