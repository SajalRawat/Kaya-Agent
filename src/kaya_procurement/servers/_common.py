"""Shared helpers for Groq-backed procurement FastMCP specialist servers."""

import json
import os
from pathlib import Path
from typing import Any, Protocol

from groq import Groq, GroqError
from pydantic import ValidationError

from kaya_procurement.metrics import estimate_cost_usd
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD, Finding, RunMetrics, Source

PROVIDER_NAME = "groq"
UNCLEAR_CONFIDENCE_CAP = round(CONFIDENCE_THRESHOLD - 0.05, 2)
EXPECTED_RUN_ERRORS = (OSError, ValueError, RuntimeError, GroqError, ValidationError, json.JSONDecodeError)


class ChatClient(Protocol):
    """Minimal structural interface for chat completion clients."""

    chat: Any


def load_indexed_document(path: Path) -> str:
    """Read a UTF-8 document and prefix each line with its 1-based line number."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(f"L{idx}: {line}" for idx, line in enumerate(lines, start=1))


def get_groq_client() -> Groq:
    """Create a Groq client using GROQ_API_KEY from the environment."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY environment variable is not set.")
    return Groq(api_key=api_key)


def call_groq_json(
    model_name: str,
    messages: list[dict[str, str]],
    state: dict[str, float | int | str],
    client: ChatClient | None = None,
) -> str:
    """Invoke Groq JSON-mode chat completion and record token usage in state."""
    groq_client = client if client is not None else get_groq_client()
    response = groq_client.chat.completions.create(
        model=model_name,
        messages=messages,
        temperature=0.0,
        response_format={"type": "json_object"},
    )
    if response.usage is not None:
        state["input_tokens"] = int(response.usage.prompt_tokens or 0)
        state["output_tokens"] = int(response.usage.completion_tokens or 0)
    return response.choices[0].message.content or "{}"


def parse_findings_list(
    raw_findings: object,
    valid_statuses: tuple[str, ...],
    default_prefix: str,
    required_docs: set[str] | None = None,
) -> list[Finding]:
    """Validate and normalize raw LLM finding dicts into Finding models."""
    if not isinstance(raw_findings, list):
        raise ValueError("LLM response JSON must contain a 'findings' list.")

    findings: list[Finding] = []
    for idx, item in enumerate(raw_findings, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Finding #{idx} must be a JSON object.")

        status_raw = str(item.get("status", "unclear")).strip().lower()
        status = status_raw if status_raw in valid_statuses else "unclear"

        sources = [Source.model_validate(s) for s in (item.get("sources") or [])]
        missing_required_docs = bool(
            required_docs and not required_docs.issubset({s.document for s in sources})
        )

        confidence = max(0.0, min(1.0, float(item.get("confidence", 0.0))))
        if (status == "unclear" or missing_required_docs) and confidence >= CONFIDENCE_THRESHOLD:
            confidence = UNCLEAR_CONFIDENCE_CAP

        findings.append(
            Finding(
                id=str(item.get("id") or f"{default_prefix}-{idx:03d}"),
                category=str(item.get("category") or "General"),
                status=status,
                summary=str(item.get("summary") or "No summary provided."),
                confidence=round(confidence, 4),
                sources=sources,
            )
        )
    return findings


def build_metrics(model_name: str, state: dict[str, float | int | str]) -> RunMetrics:
    """Build RunMetrics from a RunLogger.track state dict."""
    input_tokens = int(state["input_tokens"])
    output_tokens = int(state["output_tokens"])
    return RunMetrics(
        provider=str(state["provider"]),
        model=str(state["model"]),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=estimate_cost_usd(model_name, input_tokens, output_tokens),
        latency_ms=float(state["latency_ms"]),
    )
