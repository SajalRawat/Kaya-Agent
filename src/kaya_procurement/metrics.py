"""Per-run cost and latency logger for procurement specialist runs."""

import json
import time
import warnings
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from kaya_procurement.schemas import RunMetrics

# Rough Groq & Gemini pricing (USD per 1M tokens)
GROQ_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "llama-3.1-8b-instant": (0.05, 0.08),
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "openai/gpt-oss-120b": (0.15, 0.60),
    "qwen/qwen3.8-27b": (0.20, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for a model run based on token counts."""
    if model not in GROQ_PRICING_PER_1M:
        warnings.warn(f"Unknown Groq model pricing for '{model}'; defaulting cost_usd to 0.0.", stacklevel=2)
        return 0.0
    in_rate, out_rate = GROQ_PRICING_PER_1M[model]
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000, 6)


class RunLogger:
    """Appends structured per-run cost and latency records to a JSONL log file."""

    def __init__(self, log_path: Path | str = Path("logs/runs.jsonl")) -> None:
        self.log_path = Path(log_path)

    def log(
        self,
        specialist: str,
        metrics: RunMetrics,
        review_status: str,
        *,
        error: str | None = None,
    ) -> None:
        """Write a single run record to disk."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        record: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "specialist": specialist,
            "review_status": review_status,
            **metrics.model_dump(),
        }
        if error:
            record["error"] = error
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")

    @contextmanager
    def track(self, model: str, provider: str = "groq") -> Iterator[dict[str, float | int | str]]:
        """Context manager to measure wall-clock latency_ms for a run."""
        state: dict[str, float | int | str] = {
            "provider": provider,
            "model": model,
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_ms": 0.0,
        }
        start = time.perf_counter()
        try:
            yield state
        finally:
            state["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
