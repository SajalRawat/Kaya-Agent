"""MCP server for Specialist 2: Bid Leveling."""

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

DEFAULT_MODEL_NAME = "openai/gpt-oss-120b"
VALID_STATUSES: tuple[str, ...] = ("aligned", "exclusion", "risk", "recommended", "unclear")


mcp = MCPServer("bid-leveling-specialist")


class VendorBidSummary(BaseModel):
    """Normalized commercial and scope summary for a single bidder."""

    vendor: str
    base_price_usd: float | None = None
    normalized_price_usd: float | None = None
    exclusions: list[str] = Field(default_factory=list)
    lead_time_weeks: int | None = None
    notes: str = ""


class BidLevelingData(BaseModel):
    """Structured bid leveling payload returned inside AgentResult.data."""

    spec_path: str
    bid_paths: list[str]
    vendors: list[VendorBidSummary] = Field(default_factory=list)
    recommended_vendor: str | None = None
    recommendation_rationale: str = ""
    error: str | None = None


def _build_messages(
    spec_name: str,
    spec_indexed: str,
    bids_indexed: list[tuple[str, str]],
    compliance_summary: str | None,
) -> list[dict[str, str]]:
    """Build system and user messages for multi-vendor bid leveling."""
    system_prompt = (
        "You are a procurement Bid Leveling specialist.\n"
        "Compare all vendor bids against the project specification on a common scope basis.\n"
        "Identify hidden exclusions, commercial gaps, add-ons required for full compliance, "
        "normalized (leveled) pricing, and an award recommendation.\n\n"
        "Return ONLY valid JSON with these top-level keys:\n"
        "- \"vendors\": list of objects, each with:\n"
        "  - \"vendor\": string\n"
        "  - \"base_price_usd\": number or null\n"
        "  - \"normalized_price_usd\": number or null (base price + estimated cost of excluded/non-compliant scope)\n"
        "  - \"exclusions\": list of strings\n"
        "  - \"lead_time_weeks\": integer or null\n"
        "  - \"notes\": concise string\n"
        "- \"recommended_vendor\": string or null\n"
        "- \"recommendation_rationale\": concise string explaining the award recommendation\n"
        "- \"findings\": non-empty list of objects, each with:\n"
        "  - \"id\": e.g. \"BID-001\"\n"
        "  - \"category\": e.g. \"Hidden Exclusion\", \"Normalized Pricing\", \"Award Recommendation\"\n"
        "  - \"status\": one of \"aligned\", \"exclusion\", \"risk\", \"recommended\", \"unclear\"\n"
        "  - \"summary\": concise finding\n"
        "  - \"confidence\": float in [0.0, 1.0]\n"
        "  - \"sources\": non-empty list of {\"document\", \"location\", \"excerpt\"}\n\n"
        "Rules:\n"
        "- Cite exact document names and line references (e.g. \"Section 2 (L10)\").\n"
        "- Use \"unclear\" with confidence < 0.75 whenever pricing, scope, or lead time is TBD/ambiguous."
    )

    bid_blocks = "\n\n".join(
        f"Vendor Bid Document ({name}):\n---\n{content}\n---"
        for name, content in bids_indexed
    )
    compliance_block = (
        f"\n\nPrior Spec & Submittal Compliance Context:\n---\n{compliance_summary}\n---"
        if compliance_summary
        else ""
    )
    user_prompt = (
        f"Specification Document ({spec_name}):\n---\n{spec_indexed}\n---\n\n"
        f"{bid_blocks}{compliance_block}\n\n"
        "Level all bids to a common scope, surface hidden exclusions, and recommend an award."
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _get_model_name() -> str:
    """Resolve the Groq model name after environment variables are loaded."""
    return os.getenv("BID_LEVELING_MODEL", DEFAULT_MODEL_NAME)


def _parse_response(raw_content: str) -> tuple[list[VendorBidSummary], str | None, str, list[Finding]]:
    """Parse and validate LLM JSON output into structured bid leveling models."""
    payload = json.loads(raw_content)
    vendors = [VendorBidSummary.model_validate(v) for v in (payload.get("vendors") or [])]

    recommended_vendor = payload.get("recommended_vendor")
    if recommended_vendor is not None:
        recommended_vendor = str(recommended_vendor)
    rationale = str(payload.get("recommendation_rationale") or "")

    findings = parse_findings_list(payload.get("findings"), VALID_STATUSES, default_prefix="BID")
    return vendors, recommended_vendor, rationale, findings


def run_bid_leveling(
    spec_path: str,
    bid_paths: list[str],
    *,
    compliance_summary: str | None = None,
    client: ChatClient | None = None,
    logger: RunLogger | None = None,
) -> AgentResult[BidLevelingData]:
    """Run Bid Leveling analysis across vendor bids and log run metrics."""
    load_dotenv()
    model_name = _get_model_name()
    run_logger = logger or RunLogger()

    vendors: list[VendorBidSummary] = []
    recommended_vendor: str | None = None
    rationale = ""
    findings: list[Finding] = []
    error_message: str | None = None

    with run_logger.track(model_name, provider=PROVIDER_NAME) as state:
        try:
            spec_file = Path(spec_path)
            if not spec_file.is_file():
                raise FileNotFoundError(f"Specification file not found: {spec_path}")
            if not bid_paths:
                raise ValueError("At least one bid_path is required.")

            bids_indexed: list[tuple[str, str]] = []
            for bp in bid_paths:
                bid_file = Path(bp)
                if not bid_file.is_file():
                    raise FileNotFoundError(f"Bid file not found: {bp}")
                bids_indexed.append((bid_file.name, load_indexed_document(bid_file)))

            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=load_indexed_document(spec_file),
                bids_indexed=bids_indexed,
                compliance_summary=compliance_summary,
            )

            content = call_groq_json(model_name, messages, state, client=client)
            vendors, recommended_vendor, rationale, findings = _parse_response(content)
        except EXPECTED_RUN_ERRORS as exc:
            error_message = str(exc)

    metrics = build_metrics(model_name, state)

    overall_confidence = (
        0.0 if (error_message or not findings) else round(min(f.confidence for f in findings), 4)
    )
    data = BidLevelingData(
        spec_path=spec_path,
        bid_paths=bid_paths,
        vendors=vendors,
        recommended_vendor=recommended_vendor,
        recommendation_rationale=rationale,
        error=error_message,
    )
    result = AgentResult[BidLevelingData](
        specialist="bid_leveling",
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
def level_bids(
    spec_path: str,
    bid_paths: list[str],
    compliance_summary: str | None = None,
) -> dict:
    """Level multiple vendor bids to a common scope, expose exclusions, and recommend an award."""
    return run_bid_leveling(
        spec_path,
        bid_paths,
        compliance_summary=compliance_summary,
    ).model_dump()


if __name__ == "__main__":
    mcp.run()
