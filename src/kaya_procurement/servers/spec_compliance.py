"""MCP server for Specialist 1: Spec & Submittal Compliance."""

import json
import os
from pathlib import Path
from typing import Any, Protocol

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
DEFAULT_MODEL_NAME = "openai/gpt-oss-20b"
VALID_STATUSES: tuple[str, ...] = ("complies", "deviates", "missing", "unclear")
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)


class ChatClient(Protocol):
    """Minimal structural interface for chat completion clients."""

    chat: Any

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


def _get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def _parse_findings(
    raw_content: str,
    spec_name: str,
    submittal_name: str,
) -> list[Finding]:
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
        status = status_raw if status_raw in VALID_STATUSES else "unclear"

        raw_sources = item.get("sources") or []
        sources = [Source.model_validate(s) for s in raw_sources]
        cited_docs = {s.document for s in sources}
        has_both_docs = spec_name in cited_docs and submittal_name in cited_docs

        confidence = float(item.get("confidence", 0.0))
        confidence = max(0.0, min(1.0, confidence))
        if (status == "unclear" or not has_both_docs) and confidence >= CONFIDENCE_THRESHOLD:
            confidence = UNCLEAR_CONFIDENCE_CAP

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
                model=model_name,
                messages=messages,
                temperature=0.0,
                response_format={"type": "json_object"},
            )

            if response.usage is not None:
                state["input_tokens"] = int(response.usage.prompt_tokens or 0)
                state["output_tokens"] = int(response.usage.completion_tokens or 0)

            content = response.choices[0].message.content or "{}"
            findings = _parse_findings(content, spec_file.name, submittal_file.name)
        except Exception as exc:
            error_message = str(exc)

    input_tokens = int(state["input_tokens"])
    output_tokens = int(state["output_tokens"])
    metrics = RunMetrics(
        provider=str(state["provider"]),
        model=str(state["model"]),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost_usd(model_name, input_tokens, output_tokens),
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
