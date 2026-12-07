"""Tests for Specialist 2 (Bid Leveling) and Specialist 3 (Delivery & Schedule Risk)."""

import json
from pathlib import Path
from types import SimpleNamespace

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD
from kaya_procurement.servers.bid_leveling import (
    DEFAULT_MODEL_NAME as BID_MODEL,
    run_bid_leveling,
)
from kaya_procurement.servers.schedule_risk import (
    DEFAULT_MODEL_NAME as SCHEDULE_MODEL,
    run_schedule_risk,
)


class FakeGroqClient:
    """Minimal Groq client stub that captures prompts and returns a JSON payload."""

    def __init__(self, payload: dict, prompt_tokens: int = 510, completion_tokens: int = 240) -> None:
        self.payload = payload
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.captured_calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.captured_calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.payload)))],
            usage=SimpleNamespace(
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
            ),
        )


def test_bid_leveling_contract_and_logging(tmp_path: Path) -> None:
    """Verify bid leveling normalizes bids, enforces citations, and logs metrics."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- 65 kAIC\n- IR Windows ($18,500)\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text("# Vendor A\n- Price: $410,000\n- Excludes IR windows\n", encoding="utf-8")
    bid_b = tmp_path / "bid_b.md"
    bid_b.write_text("# Vendor B\n- Price: $435,000\n- Includes IR windows\n", encoding="utf-8")

    payload = {
        "vendors": [
            {
                "vendor": "Vendor A",
                "base_price_usd": 410000,
                "normalized_price_usd": 428500,
                "exclusions": ["IR windows (+$18,500)"],
                "lead_time_weeks": 16,
                "notes": "Low base price but excludes IR windows.",
            },
            {
                "vendor": "Vendor B",
                "base_price_usd": 435000,
                "normalized_price_usd": 435000,
                "exclusions": [],
                "lead_time_weeks": 17,
                "notes": "Fully compliant turnkey scope.",
            },
        ],
        "recommended_vendor": "Vendor A",
        "recommendation_rationale": "Lowest normalized cost even after adding IR windows.",
        "findings": [
            {
                "id": "BID-001",
                "category": "Hidden Exclusion",
                "status": "exclusion",
                "summary": "Vendor A excludes IR windows; normalized total adds $18,500.",
                "confidence": 0.92,
                "sources": [
                    {"document": "bid_a.md", "location": "L3", "excerpt": "Excludes IR windows"},
                    {"document": "spec.md", "location": "L3", "excerpt": "IR Windows"},
                ],
            }
        ],
    }

    log_file = tmp_path / "runs.jsonl"
    result = run_bid_leveling(
        str(spec),
        [str(bid_a), str(bid_b)],
        compliance_summary="Vendor A missing IR windows.",
        client=FakeGroqClient(payload),
        logger=RunLogger(log_path=log_file),
    )

    assert result.specialist == "bid_leveling"
    assert result.review_status == "approved"
    assert result.data.recommended_vendor == "Vendor A"
    assert len(result.data.vendors) == 2
    assert result.metrics.model == BID_MODEL
    assert result.metrics.cost_usd > 0.0

    logged = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert logged["specialist"] == "bid_leveling"
    assert logged["model"] == BID_MODEL


def test_schedule_risk_unclear_triggers_human_review(tmp_path: Path) -> None:
    """Verify unclear schedule findings cap confidence below threshold and flag review."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- Delivery: 18 weeks ARO\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text("# Vendor A\n- Delivery: TBD after submittals\n", encoding="utf-8")

    payload = {
        "overall_risk_level": "high",
        "critical_items": [
            {
                "rank": 1,
                "item": "Main Switchgear Fabrication",
                "vendor": "Vendor A",
                "lead_time_weeks": None,
                "risk_level": "high",
                "mitigation": "Require binding lead-time schedule before PO award.",
            }
        ],
        "findings": [
            {
                "id": "SCH-001",
                "category": "Lead Time",
                "status": "unclear",
                "summary": "Vendor A lists lead time as TBD after submittals.",
                "confidence": 0.91,
                "sources": [
                    {"document": "bid_a.md", "location": "L2", "excerpt": "Delivery: TBD after submittals"}
                ],
            }
        ],
    }

    log_file = tmp_path / "runs.jsonl"
    result = run_schedule_risk(
        str(spec),
        [str(bid_a)],
        target_on_site_weeks=18,
        client=FakeGroqClient(payload),
        logger=RunLogger(log_path=log_file),
    )

    assert result.specialist == "schedule_risk"
    assert result.confidence < CONFIDENCE_THRESHOLD
    assert result.review_status == "needs_human_review"
    assert result.data.critical_items[0].rank == 1
    assert result.metrics.model == SCHEDULE_MODEL
    assert result.metrics.cost_usd > 0.0


def test_bid_leveling_error_paths(tmp_path: Path, monkeypatch) -> None:
    """Verify missing files, empty bid_paths, missing API key, and missing findings return needs_human_review."""
    log_file = tmp_path / "runs.jsonl"
    logger = RunLogger(log_path=log_file)

    missing_spec = run_bid_leveling(str(tmp_path / "nope.md"), ["b.md"], logger=logger)
    assert missing_spec.review_status == "needs_human_review"
    assert missing_spec.confidence == 0.0
    assert missing_spec.data.error

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    empty_bids = run_bid_leveling(str(spec), [], logger=logger)
    assert empty_bids.review_status == "needs_human_review"
    assert empty_bids.data.error == "At least one bid_path is required."

    bid = tmp_path / "bid.md"
    bid.write_text("# Bid\n", encoding="utf-8")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr("kaya_procurement.servers.bid_leveling.load_dotenv", lambda: None)
    no_key = run_bid_leveling(str(spec), [str(bid)], logger=logger)
    assert no_key.review_status == "needs_human_review"
    assert "GROQ_API_KEY" in (no_key.data.error or "")

    bad_json = run_bid_leveling(
        str(spec),
        [str(bid)],
        client=FakeGroqClient({"vendors": []}),
        logger=logger,
    )
    assert bad_json.review_status == "needs_human_review"
    assert "findings" in (bad_json.data.error or "")


def test_schedule_risk_normalizes_case_and_handles_missing_files(tmp_path: Path) -> None:
    """Verify uppercase risk levels normalize cleanly and missing files fail safely."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    bid = tmp_path / "bid.md"
    bid.write_text("# Bid\n", encoding="utf-8")
    log_file = tmp_path / "runs.jsonl"

    payload = {
        "overall_risk_level": "HIGH",
        "critical_items": [
            {
                "rank": 1,
                "item": "Breaker Frame",
                "vendor": "Vendor B",
                "lead_time_weeks": 22,
                "risk_level": "HIGH",
                "mitigation": "Expedite.",
            }
        ],
        "findings": [
            {
                "id": "SCH-001",
                "category": "Lead Time",
                "status": "high_risk",
                "summary": "22w exceeds 18w.",
                "confidence": 0.9,
                "sources": [{"document": "bid.md", "location": "L1"}],
            }
        ],
    }
    res = run_schedule_risk(
        str(spec),
        [str(bid)],
        client=FakeGroqClient(payload),
        logger=RunLogger(log_path=log_file),
    )
    assert res.data.overall_risk_level == "high"
    assert res.data.critical_items[0].risk_level == "high"

    missing = run_schedule_risk(str(spec), [str(tmp_path / "missing.md")], logger=RunLogger(log_path=log_file))
    assert missing.review_status == "needs_human_review"
    assert missing.confidence == 0.0
    assert missing.data.error

