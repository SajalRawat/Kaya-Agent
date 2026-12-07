"""MCP server for Specialist 3: Delivery & Schedule Risk."""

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
VALID_STATUSES: tuple[str, ...] = ("high_risk", "medium_risk", "low_risk", "unclear")
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)


class ChatClient(Protocol):
    """Minimal structural interface for chat completion clients."""

    chat: Any


mcp = MCPServer("schedule-risk-specialist")


class ScheduleRiskItem(BaseModel):
    """A ranked schedule-critical item and its mitigation."""

    rank: int = Field(..., ge=1)
    item: str
    vendor: str = "All"
    lead_time_weeks: int | None = None
    risk_level: str
    mitigation: str


class ScheduleRiskData(BaseModel):
    """Structured schedule risk payload returned inside AgentResult.data."""

    spec_path: str
    bid_paths: list[str]
    target_on_site_weeks: int
    overall_risk_level: str = "unknown"
    critical_items: list[ScheduleRiskItem] = Field(default_factory=list)
    error: str | None = None


def _load_indexed_document(path: Path) -> str:
    """Read a UTF-8 document and prefix each line with its 1-based line number."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))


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


def _get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def _parse_response(raw_content: str) -> tuple[str, list[ScheduleRiskItem], list[Finding]]:
    """Parse and validate LLM JSON output into structured schedule risk models."""
    payload = json.loads(raw_content)
    overall_risk = str(payload.get("overall_risk_level") or "medium").lower()

    raw_items = payload.get("critical_items") or []
    critical_items = [ScheduleRiskItem.model_validate(item) for item in raw_items]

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
                id=str(item.get("id") or f"SCH-{idx:03d}"),
                category=str(item.get("category") or "Schedule Risk"),
                status=status,
                summary=str(item.get("summary") or "No summary provided."),
                confidence=round(confidence, 4),
                sources=sources,
            )
        )

    return overall_risk, critical_items, findings


def run_schedule_risk(
    spec_path: str,
    bid_paths: list[str],
    *,
    target_on_site_weeks: int = 18,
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
                target_on_site_weeks=target_on_site_weeks,
                bid_leveling_summary=bid_leveling_summary,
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
            overall_risk, critical_items, findings = _parse_response(content)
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
    bid_leveling_summary: str | None = None,
) -> dict:
    """Rank schedule-critical items across bids and propose mitigations."""
    return run_schedule_risk(
        spec_path,
        bid_paths,
        target_on_site_weeks=target_on_site_weeks,
        bid_leveling_summary=bid_leveling_summary,
    ).model_dump()


if __name__ == "__main__":
    mcp.run()
