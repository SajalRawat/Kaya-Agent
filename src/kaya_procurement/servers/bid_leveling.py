"""MCP server for Specialist 2: Bid Leveling."""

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
DEFAULT_MODEL_NAME = "openai/gpt-oss-120b"
VALID_STATUSES: tuple[str, ...] = ("aligned", "exclusion", "risk", "recommended", "unclear")
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)


class ChatClient(Protocol):
    """Minimal structural interface for chat completion clients."""

    chat: Any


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


def _load_indexed_document(path: Path) -> str:
    """Read a UTF-8 document and prefix each line with its 1-based line number."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))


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


def _get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def _parse_response(raw_content: str) -> tuple[list[VendorBidSummary], str | None, str, list[Finding]]:
    """Parse and validate LLM JSON output into structured bid leveling models."""
    payload = json.loads(raw_content)

    raw_vendors = payload.get("vendors") or []
    vendors = [VendorBidSummary.model_validate(v) for v in raw_vendors]

    recommended_vendor = payload.get("recommended_vendor")
    if recommended_vendor is not None:
        recommended_vendor = str(recommended_vendor)
    rationale = str(payload.get("recommendation_rationale") or "")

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

        confidence = float(item.get("confidence", 0.0))
        confidence = max(0.0, min(1.0, confidence))
        if status == "unclear" and confidence >= CONFIDENCE_THRESHOLD:
            confidence = UNCLEAR_CONFIDENCE_CAP

        findings.append(
            Finding(
                id=str(item.get("id") or f"BID-{idx:03d}"),
                category=str(item.get("category") or "Bid Leveling"),
                status=status,
                summary=str(item.get("summary") or "No summary provided."),
                confidence=round(confidence, 4),
                sources=sources,
            )
        )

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
                bids_indexed.append((bid_file.name, _load_indexed_document(bid_file)))

            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=_load_indexed_document(spec_file),
                bids_indexed=bids_indexed,
                compliance_summary=compliance_summary,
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
            vendors, recommended_vendor, rationale, findings = _parse_response(content)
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
