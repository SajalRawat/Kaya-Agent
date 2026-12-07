"""MCP server skeleton for Specialist 1: Spec & Submittal Compliance."""

from mcp.server.fastmcp import FastMCP

from kaya_procurement.metrics import RunLogger, estimate_cost_usd
from kaya_procurement.schemas import AgentResult, RunMetrics

MODEL_NAME = "llama-3.1-8b-instant"

mcp = FastMCP("spec-compliance-specialist")


@mcp.tool()
def check_spec_compliance(spec_path: str, submittal_path: str) -> dict:
    """Compare a vendor submittal against a project specification.

    Stub skeleton only — specialist logic not yet implemented.
    """
    logger = RunLogger()
    with logger.track(MODEL_NAME) as state:
        metrics = RunMetrics(
            model=MODEL_NAME,
            input_tokens=0,
            output_tokens=0,
            cost_usd=estimate_cost_usd(MODEL_NAME, 0, 0),
            latency_ms=float(state["latency_ms"]),
        )
        result = AgentResult[dict](
            specialist="spec_compliance",
            confidence=0.0,
            findings=[],
            data={
                "status": "not_implemented",
                "spec_path": spec_path,
                "submittal_path": submittal_path,
            },
            metrics=metrics,
        )
    logger.log(
        specialist=result.specialist,
        metrics=result.metrics,
        review_status=result.review_status,
    )
    return result.model_dump()


if __name__ == "__main__":
    mcp.run()
