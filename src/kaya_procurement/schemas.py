"""Shared Pydantic v2 schemas across all procurement specialist agents."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator

CONFIDENCE_THRESHOLD: float = 0.75

T = TypeVar("T")


class Source(BaseModel):
    """Citation pointing to a specific document location or URL."""

    document: str = Field(..., min_length=1, description="Document name or identifier")
    location: str = Field(..., min_length=1, description="Page, row, or section reference")
    url: str | None = Field(default=None, description="Optional source URL")
    excerpt: str | None = Field(default=None, description="Optional supporting quote")


class Finding(BaseModel):
    """A single cited finding produced by a specialist agent."""

    id: str = Field(..., min_length=1)
    category: str = Field(..., min_length=1)
    status: str = Field(..., min_length=1)
    summary: str = Field(..., min_length=1)
    confidence: float = Field(..., ge=0.0, le=1.0)
    sources: list[Source] = Field(
        ...,
        min_length=1,
        description="Every finding must cite at least one source.",
    )


class RunMetrics(BaseModel):
    """Per-run model, token, cost, and latency telemetry."""

    provider: str = Field(default="groq", min_length=1)
    model: str = Field(..., min_length=1)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class AgentResult(BaseModel, Generic[T]):
    """Standardized output envelope shared across all specialists."""

    specialist: str = Field(..., min_length=1)
    review_status: Literal["approved", "needs_human_review"] = "approved"
    confidence: float = Field(..., ge=0.0, le=1.0)
    findings: list[Finding] = Field(default_factory=list)
    data: T
    metrics: RunMetrics

    @model_validator(mode="after")
    def _enforce_confidence_threshold(self) -> "AgentResult[T]":
        """Force needs_human_review if overall or any finding confidence is below threshold."""
        if self.confidence < CONFIDENCE_THRESHOLD or any(
            f.confidence < CONFIDENCE_THRESHOLD for f in self.findings
        ):
            self.review_status = "needs_human_review"
        return self
