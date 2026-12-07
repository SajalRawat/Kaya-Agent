"""MCP server for Specialist 2: Bid Leveling."""

import os
from pathlib import Path
from typing import Any, Literal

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
    UNCLEAR_CONFIDENCE_CAP,
    ChatClient,
    build_metrics,
    call_groq_json,
    format_bid_blocks,
    format_prior_result,
    has_ungrounded_numbers,
    is_vendor_grounded,
    load_spec_and_bids,
    parse_findings_list,
    parse_json_object,
    verify_quote,
)

DEFAULT_MODEL_NAME = "openai/gpt-oss-120b"
VALID_STATUSES: tuple[str, ...] = ("aligned", "exclusion", "risk", "recommended", "unclear")


mcp = MCPServer("bid-leveling-specialist")


class PriceAdder(BaseModel):
    """A single scope exclusion or required adder for bid leveling."""

    description: str
    amount_usd: float | None = None
    status: Literal["priced", "unpriced"] = "unpriced"
    quote: str | None = None
    document: str | None = None


class VendorBidSummary(BaseModel):
    """Normalized commercial and scope summary for a single bidder."""

    vendor: str
    base_price_usd: float | None = None
    base_price_quote: str | None = None
    adders: list[PriceAdder] = Field(default_factory=list)
    normalized_price_usd: float | None = None
    leveling_formula: str = ""
    has_unpriced_adders: bool = False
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
        "Identify hidden exclusions, commercial gaps, sourced adders, and an award recommendation.\n\n"
        "Return ONLY valid JSON with these top-level keys:\n"
        "- \"vendors\": list of objects, each with:\n"
        "  - \"vendor\": string (exact vendor name from the bid)\n"
        "  - \"base_price_usd\": number or null (must appear verbatim in the bid)\n"
        "  - \"base_price_quote\": exact quote from the bid containing the base price\n"
        "  - \"adders\": list of scope exclusions/required adders, each with:\n"
        "    - \"description\": string\n"
        "    - \"amount_usd\": number ONLY if explicitly quoted in the bid, otherwise null\n"
        "    - \"status\": \"priced\" if quoted in the bid, \"unpriced\" if not quoted\n"
        "    - \"quote\": exact quote from the bid\n"
        "    - \"document\": exact bid filename\n"
        "  - \"exclusions\": list of concise strings\n"
        "  - \"lead_time_weeks\": integer or null\n"
        "  - \"notes\": concise string (do NOT include estimated prices or computed totals)\n"
        "- \"recommended_vendor\": string or null\n"
        "- \"recommendation_rationale\": concise string (do NOT perform arithmetic or invent prices)\n"
        "- \"findings\": non-empty list of objects, each with:\n"
        "  - \"id\": e.g. \"BID-001\"\n"
        "  - \"category\": e.g. \"Hidden Exclusion\", \"Normalized Pricing\", \"Award Recommendation\"\n"
        "  - \"status\": one of \"aligned\", \"exclusion\", \"risk\", \"recommended\", \"unclear\"\n"
        "  - \"summary\": concise finding using ONLY numbers/prices that appear verbatim in the documents "
        "(write \"unpriced\" for unquoted adders; do NOT estimate prices or compute totals in prose)\n"
        "  - \"confidence\": float in [0.0, 1.0]\n"
        "  - \"sources\": non-empty list of {\"document\", \"location\", \"excerpt\"}\n\n"
        "Strict rules:\n"
        "- NEVER estimate or invent prices. Any unquoted adder MUST be marked \"unpriced\" with amount_usd=null.\n"
        "- Do NOT compute normalized totals yourself; code will compute totals from base_price_usd + priced adders.\n"
        "- Cite exact document names and line references (e.g. \"Section 2 (L10)\").\n"
        "- Use \"unclear\" with confidence < 0.75 whenever pricing, scope, adders, or lead time is unpriced or ambiguous."
    )

    bid_blocks = format_bid_blocks(bids_indexed)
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


def _parse_response(
    raw_content: str,
    doc_texts: dict[str, str],
) -> tuple[list[VendorBidSummary], str | None, str, list[Finding], bool]:
    """Parse LLM JSON, verify sourced prices, and compute leveled totals in code."""
    payload = parse_json_object(raw_content)
    vendors = [VendorBidSummary.model_validate(v) for v in (payload.get("vendors") or [])]

    recommended_vendor = payload.get("recommended_vendor")
    if recommended_vendor is not None:
        recommended_vendor = str(recommended_vendor)
    rationale = str(payload.get("recommendation_rationale") or "")

    combined_corpus = "\n".join(doc_texts.values())
    grounding_failed = False
    derived_numbers: set[str] = set()

    for v in vendors:
        # Ignore any model-supplied arithmetic; recompute from sourced line items in code.
        v.normalized_price_usd = None
        v.leveling_formula = ""
        v.has_unpriced_adders = False

        if not is_vendor_grounded(v.vendor, combined_corpus):
            grounding_failed = True
        if not verify_quote(v.base_price_quote, combined_corpus):
            grounding_failed = True
        if v.base_price_usd is not None and has_ungrounded_numbers(
            f"${v.base_price_usd}", combined_corpus
        ):
            grounding_failed = True

        priced_amounts: list[float] = []
        for adder in v.adders:
            quote_corpus = (
                doc_texts.get(adder.document, "") if adder.document else combined_corpus
            )
            quote_ok = bool(quote_corpus) and verify_quote(adder.quote, quote_corpus)
            if not quote_ok:
                adder.amount_usd = None
                adder.status = "unpriced"
                v.has_unpriced_adders = True
                grounding_failed = True
            elif adder.amount_usd is not None:
                if has_ungrounded_numbers(f"${adder.amount_usd}", quote_corpus):
                    adder.amount_usd = None
                    adder.status = "unpriced"
                    v.has_unpriced_adders = True
                    grounding_failed = True
                else:
                    adder.status = "priced"
                    priced_amounts.append(adder.amount_usd)
            else:
                adder.status = "unpriced"
                v.has_unpriced_adders = True

        if v.base_price_usd is not None:
            total = round(v.base_price_usd + sum(priced_amounts), 2)
            v.normalized_price_usd = total
            terms = [f"${v.base_price_usd:,.0f}"] + [f"${amt:,.0f}" for amt in priced_amounts]
            suffix = " + unpriced" if v.has_unpriced_adders else ""
            v.leveling_formula = f"{' + '.join(terms)}{suffix} = ${total:,.0f}"
            derived_numbers.add(str(total))

    for v in vendors:
        for free_text in (v.notes, *v.exclusions):
            if has_ungrounded_numbers(free_text, combined_corpus, extra_allowed=derived_numbers):
                grounding_failed = True
    if has_ungrounded_numbers(rationale, combined_corpus, extra_allowed=derived_numbers):
        grounding_failed = True

    if recommended_vendor and not is_vendor_grounded(recommended_vendor, combined_corpus):
        grounding_failed = True

    findings = parse_findings_list(
        payload.get("findings"),
        VALID_STATUSES,
        default_prefix="BID",
        doc_texts=doc_texts,
        extra_allowed_numbers=derived_numbers,
    )
    if any(v.has_unpriced_adders for v in vendors):
        grounding_failed = True

    return vendors, recommended_vendor, rationale, findings, grounding_failed


def run_bid_leveling(
    spec_path: str,
    bid_paths: list[str],
    *,
    compliance_result: AgentResult[Any] | dict[str, Any] | None = None,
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
    grounding_failed = False

    with run_logger.track(model_name, provider=PROVIDER_NAME) as state:
        try:
            spec_file, spec_indexed, bids_indexed, doc_texts = load_spec_and_bids(
                spec_path, bid_paths
            )

            prior_context = compliance_summary or format_prior_result(compliance_result)
            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=spec_indexed,
                bids_indexed=bids_indexed,
                compliance_summary=prior_context,
            )

            content = call_groq_json(model_name, messages, state, client=client)
            vendors, recommended_vendor, rationale, findings, grounding_failed = _parse_response(
                content, doc_texts
            )
        except EXPECTED_RUN_ERRORS as exc:
            error_message = str(exc)

    metrics = build_metrics(model_name, state)

    overall_confidence = (
        0.0 if (error_message or not findings) else round(min(f.confidence for f in findings), 4)
    )
    if grounding_failed and overall_confidence > UNCLEAR_CONFIDENCE_CAP:
        overall_confidence = UNCLEAR_CONFIDENCE_CAP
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
        error=error_message,
    )
    return result


@mcp.tool()
def level_bids(
    spec_path: str,
    bid_paths: list[str],
    compliance_result: dict[str, Any] | None = None,
    compliance_summary: str | None = None,
) -> dict:
    """Level multiple vendor bids to a common scope, expose exclusions, and recommend an award."""
    return run_bid_leveling(
        spec_path,
        bid_paths,
        compliance_result=compliance_result,
        compliance_summary=compliance_summary,
    ).model_dump()


if __name__ == "__main__":
    mcp.run()
