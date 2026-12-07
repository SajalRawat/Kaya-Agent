"""MCP server for Specialist 3: Delivery & Schedule Risk."""

import os
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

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
    format_prior_result,
    has_ungrounded_numbers,
    is_vendor_grounded,
    load_document,
    parse_findings_list,
    parse_json_object,
)

DEFAULT_MODEL_NAME = "llama-3.3-70b-versatile"
VALID_STATUSES: tuple[str, ...] = ("high_risk", "medium_risk", "low_risk", "unclear")


mcp = MCPServer("schedule-risk-specialist")


RiskLevel = Literal["high", "medium", "low"]


class ScheduleRiskItem(BaseModel):
    """A ranked schedule-critical item and its mitigation."""

    rank: int = Field(..., ge=1)
    item: str
    vendor: str = "All"
    lead_time_weeks: int | None = None
    risk_level: RiskLevel
    mitigation: str

    @field_validator("risk_level", mode="before")
    @classmethod
    def _normalize_risk_level(cls, value: object) -> str:
        normalized = str(value).strip().lower()
        return normalized if normalized in ("high", "medium", "low") else "medium"


class ScheduleRiskData(BaseModel):
    """Structured schedule risk payload returned inside AgentResult.data."""

    spec_path: str
    bid_paths: list[str]
    target_on_site_weeks: int
    overall_risk_level: Literal["high", "medium", "low", "unknown"] = "unknown"
    critical_items: list[ScheduleRiskItem] = Field(default_factory=list)
    error: str | None = None


def _build_messages(
    spec_name: str,
    spec_indexed: str,
    bids_indexed: list[tuple[str, str]],
    target_on_site_weeks: int,
    bid_leveling_summary: str | None,
) -> list[dict[str, str]]:
    """Build system and user messages for schedule risk ranking and mitigations."""
    system_prompt = (
        "You are a procurement Delivery & Schedule Risk specialist.\n"
        f"Evaluate vendor lead times, submittal gates, and long-lead items against the target "
        f"delivery deadline of {target_on_site_weeks} weeks ARO.\n"
        "Rank schedule-critical items from highest to lowest risk and propose concrete mitigations.\n\n"
        "Return ONLY valid JSON with these top-level keys (include ALL three keys):\n"
        "- \"overall_risk_level\": one of \"high\", \"medium\", \"low\"\n"
        "- \"findings\": non-empty list of objects (REQUIRED), each with:\n"
        "  - \"id\": e.g. \"SCH-001\"\n"
        "  - \"category\": e.g. \"Lead Time\", \"Submittal Gate\", \"Witness Test\", \"Freight\"\n"
        "  - \"status\": one of \"high_risk\", \"medium_risk\", \"low_risk\", \"unclear\"\n"
        "  - \"summary\": concise risk summary and mitigation\n"
        "  - \"confidence\": float in [0.0, 1.0]\n"
        "  - \"sources\": non-empty list of {\"document\", \"location\", \"excerpt\"}\n"
        "- \"critical_items\": list of objects ordered by rank (1 = highest risk), each with:\n"
        "  - \"rank\": integer >= 1\n"
        "  - \"item\": string\n"
        "  - \"vendor\": string\n"
        "  - \"lead_time_weeks\": integer or null\n"
        "  - \"risk_level\": \"high\", \"medium\", or \"low\"\n"
        "  - \"mitigation\": concrete actionable mitigation\n\n"
        "Rules:\n"
        "- Cite exact document names and line references (e.g. \"Section 3 (L18)\").\n"
        "- Use \"unclear\" with confidence < 0.75 if lead time is TBD or conditional."
    )

    bid_blocks = "\n\n".join(
        f"Vendor Bid Document ({name}):\n---\n{content}\n---"
        for name, content in bids_indexed
    )
    leveling_block = (
        f"\n\nPrior Bid Leveling Context:\n---\n{bid_leveling_summary}\n---"
        if bid_leveling_summary
        else ""
    )
    user_prompt = (
        f"Specification Document ({spec_name}):\n---\n{spec_indexed}\n---\n\n"
        f"{bid_blocks}{leveling_block}\n\n"
        f"Target delivery: {target_on_site_weeks} weeks ARO. Rank schedule-critical items and suggest mitigations."
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _get_model_name() -> str:
    """Resolve the Groq model name after environment variables are loaded."""
    return os.getenv("SCHEDULE_RISK_MODEL", DEFAULT_MODEL_NAME)


def _parse_response(
    raw_content: str,
    doc_texts: dict[str, str],
    target_on_site_weeks: int,
) -> tuple[str, list[ScheduleRiskItem], list[Finding], bool]:
    """Parse and validate LLM JSON output into structured schedule risk models."""
    payload = parse_json_object(raw_content)
    overall_risk_raw = str(payload.get("overall_risk_level") or "medium").strip().lower()
    overall_risk = overall_risk_raw if overall_risk_raw in ("high", "medium", "low") else "medium"
    critical_items = [
        ScheduleRiskItem.model_validate(item) for item in (payload.get("critical_items") or [])
    ]
    findings = parse_findings_list(
        payload.get("findings"),
        VALID_STATUSES,
        default_prefix="SCH",
        doc_texts=doc_texts,
        extra_allowed_numbers={str(target_on_site_weeks)},
    )

    combined_corpus = "\n".join(doc_texts.values())
    grounding_failed = False
    for item in critical_items:
        if not is_vendor_grounded(item.vendor, combined_corpus):
            grounding_failed = True
        if item.lead_time_weeks is not None and has_ungrounded_numbers(
            str(item.lead_time_weeks),
            combined_corpus,
            extra_allowed={str(target_on_site_weeks)},
        ):
            grounding_failed = True

    return overall_risk, critical_items, findings, grounding_failed


def run_schedule_risk(
    spec_path: str,
    bid_paths: list[str],
    *,
    target_on_site_weeks: int = 18,
    bid_leveling_result: AgentResult[Any] | dict[str, Any] | None = None,
    bid_leveling_summary: str | None = None,
    client: ChatClient | None = None,
    logger: RunLogger | None = None,
) -> AgentResult[ScheduleRiskData]:
    """Run Delivery & Schedule Risk analysis and log run metrics."""
    load_dotenv()
    model_name = _get_model_name()
    run_logger = logger or RunLogger()

    overall_risk = "unknown"
    critical_items: list[ScheduleRiskItem] = []
    findings: list[Finding] = []
    error_message: str | None = None
    grounding_failed = False

    with run_logger.track(model_name, provider=PROVIDER_NAME) as state:
        try:
            spec_file = Path(spec_path)
            if not spec_file.is_file():
                raise FileNotFoundError(f"Specification file not found: {spec_path}")
            if not bid_paths:
                raise ValueError("At least one bid_path is required.")

            spec_raw, spec_indexed = load_document(spec_file)
            doc_texts: dict[str, str] = {spec_file.name: spec_raw}
            bids_indexed: list[tuple[str, str]] = []
            for bp in bid_paths:
                bid_file = Path(bp)
                if not bid_file.is_file():
                    raise FileNotFoundError(f"Bid file not found: {bp}")
                bid_raw, bid_indexed = load_document(bid_file)
                doc_texts[bid_file.name] = bid_raw
                bids_indexed.append((bid_file.name, bid_indexed))

            prior_context = bid_leveling_summary or format_prior_result(bid_leveling_result)
            messages = _build_messages(
                spec_name=spec_file.name,
                spec_indexed=spec_indexed,
                bids_indexed=bids_indexed,
                target_on_site_weeks=target_on_site_weeks,
                bid_leveling_summary=prior_context,
            )

            content = call_groq_json(model_name, messages, state, client=client)
            overall_risk, critical_items, findings, grounding_failed = _parse_response(
                content, doc_texts, target_on_site_weeks
            )
        except EXPECTED_RUN_ERRORS as exc:
            error_message = str(exc)

    metrics = build_metrics(model_name, state)

    overall_confidence = (
        0.0 if (error_message or not findings) else round(min(f.confidence for f in findings), 4)
    )
    if grounding_failed and overall_confidence > UNCLEAR_CONFIDENCE_CAP:
        overall_confidence = UNCLEAR_CONFIDENCE_CAP
    data = ScheduleRiskData(
        spec_path=spec_path,
        bid_paths=bid_paths,
        target_on_site_weeks=target_on_site_weeks,
        overall_risk_level=overall_risk,
        critical_items=critical_items,
        error=error_message,
    )
    result = AgentResult[ScheduleRiskData](
        specialist="schedule_risk",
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
def assess_schedule_risk(
    spec_path: str,
    bid_paths: list[str],
    target_on_site_weeks: int = 18,
    bid_leveling_result: dict[str, Any] | None = None,
    bid_leveling_summary: str | None = None,
) -> dict:
    """Rank schedule-critical items across bids and propose mitigations."""
    return run_schedule_risk(
        spec_path,
        bid_paths,
        target_on_site_weeks=target_on_site_weeks,
        bid_leveling_result=bid_leveling_result,
        bid_leveling_summary=bid_leveling_summary,
    ).model_dump()


if __name__ == "__main__":
    mcp.run()
