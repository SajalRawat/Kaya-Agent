"""Tests covering hackathon audit fixes (quote verification, grounding, chaining, failure handling)."""

import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from kaya_procurement.metrics import RunLogger
from kaya_procurement.schemas import CONFIDENCE_THRESHOLD
from kaya_procurement.servers.bid_leveling import run_bid_leveling
from kaya_procurement.servers.schedule_risk import run_schedule_risk
from kaya_procurement.servers.spec_compliance import run_compliance_check


class RawResponseClient:
    """Stub client returning raw string content or raising a configured exception."""

    def __init__(
        self,
        raw_content: str = "{}",
        exc: Exception | None = None,
    ) -> None:
        self.raw_content = raw_content
        self.exc = exc
        self.captured_calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.captured_calls.append(kwargs)
        if self.exc is not None:
            raise self.exc
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.raw_content))],
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
        )


def test_quote_verification_whitespace_normalized_and_downgrade_on_mismatch(tmp_path: Path) -> None:
    """Whitespace-normalized quotes pass; fabricated quotes downgrade status and confidence."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- Voltage:   480Y/277V,\n  60 Hz\n", encoding="utf-8")
    submittal = tmp_path / "submittal.md"
    submittal.write_text("# Submittal\n- Voltage: 480Y/277V, 60 Hz\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    # Matching quote with different whitespace should stay approved
    ok_payload = {
        "findings": [
            {
                "id": "REQ-001",
                "category": "Electrical",
                "status": "complies",
                "summary": "Matches 480Y/277V, 60 Hz.",
                "confidence": 0.95,
                "sources": [
                    {"document": "spec.md", "location": "L2", "excerpt": "Voltage: 480Y/277V, 60 Hz"},
                    {"document": "submittal.md", "location": "L2", "excerpt": "480Y/277V, 60 Hz"},
                ],
            }
        ]
    }
    ok_res = run_compliance_check(
        str(spec), str(submittal), client=RawResponseClient(json.dumps(ok_payload)), logger=logger
    )
    assert ok_res.review_status == "approved"
    assert ok_res.findings[0].status == "complies"

    # Non-existent quote must downgrade to unclear + low confidence + needs_human_review
    bad_payload = {
        "findings": [
            {
                "id": "REQ-001",
                "category": "Electrical",
                "status": "complies",
                "summary": "Matches 480Y/277V, 60 Hz.",
                "confidence": 0.99,
                "sources": [
                    {"document": "spec.md", "location": "L2", "excerpt": "this quote is not in spec"},
                    {"document": "submittal.md", "location": "L2", "excerpt": "480Y/277V, 60 Hz"},
                ],
            }
        ]
    }
    bad_res = run_compliance_check(
        str(spec), str(submittal), client=RawResponseClient(json.dumps(bad_payload)), logger=logger
    )
    assert bad_res.findings[0].status == "unclear"
    assert bad_res.findings[0].confidence < CONFIDENCE_THRESHOLD
    assert bad_res.review_status == "needs_human_review"


def test_invented_vendor_or_price_triggers_needs_human_review(tmp_path: Path) -> None:
    """Invented vendor names or ungrounded prices/numbers cannot produce an approved result."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- 65 kAIC\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text("# Vendor A\n- Price: $410,000\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    # Invented vendor + invented price in Bid Leveling
    invented_bid_payload = {
        "vendors": [
            {
                "vendor": "Phantom Electric Corp",
                "base_price_usd": 999000,
                "normalized_price_usd": 999000,
                "exclusions": [],
                "lead_time_weeks": 12,
                "notes": "",
            }
        ],
        "recommended_vendor": "Phantom Electric Corp",
        "recommendation_rationale": "Invented",
        "findings": [
            {
                "id": "BID-001",
                "category": "Pricing",
                "status": "aligned",
                "summary": "Phantom Electric Corp quoted $999,000.",
                "confidence": 0.95,
                "sources": [{"document": "bid_a.md", "location": "L2", "excerpt": "Price: $410,000"}],
            }
        ],
    }
    bid_res = run_bid_leveling(
        str(spec),
        [str(bid_a)],
        client=RawResponseClient(json.dumps(invented_bid_payload)),
        logger=logger,
    )
    assert bid_res.confidence < CONFIDENCE_THRESHOLD
    assert bid_res.review_status == "needs_human_review"

    # Invented number in Spec Compliance
    invented_num_payload = {
        "findings": [
            {
                "id": "REQ-001",
                "category": "Electrical",
                "status": "complies",
                "summary": "Rated for 85 kAIC.",
                "confidence": 0.95,
                "sources": [
                    {"document": "spec.md", "location": "L2", "excerpt": "65 kAIC"},
                    {"document": "bid_a.md", "location": "L2", "excerpt": "Price: $410,000"},
                ],
            }
        ]
    }
    comp_res = run_compliance_check(
        str(spec),
        str(bid_a),
        client=RawResponseClient(json.dumps(invented_num_payload)),
        logger=logger,
    )
    assert comp_res.findings[0].status == "unclear"
    assert comp_res.review_status == "needs_human_review"


def test_agent_result_chaining_across_all_specialists(tmp_path: Path) -> None:
    """All three specialists accept prior AgentResult objects without manual re-entry."""
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n- 65 kAIC\n- Delivery: 18 weeks ARO\n", encoding="utf-8")
    bid_a = tmp_path / "bid_a.md"
    bid_a.write_text("# Vendor A\n- 65 kAIC\n- Price: $410,000\n- Delivery: 16 weeks ARO\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    comp_client = RawResponseClient(
        json.dumps(
            {
                "findings": [
                    {
                        "id": "REQ-001",
                        "category": "Electrical",
                        "status": "complies",
                        "summary": "Matches 65 kAIC.",
                        "confidence": 0.95,
                        "sources": [
                            {"document": "spec.md", "location": "L2", "excerpt": "65 kAIC"},
                            {"document": "bid_a.md", "location": "L2", "excerpt": "65 kAIC"},
                        ],
                    }
                ]
            }
        )
    )
    comp_res = run_compliance_check(str(spec), str(bid_a), client=comp_client, logger=logger)

    bid_client = RawResponseClient(
        json.dumps(
            {
                "vendors": [
                    {
                        "vendor": "Vendor A",
                        "base_price_usd": 410000,
                        "normalized_price_usd": 410000,
                        "exclusions": [],
                        "lead_time_weeks": 16,
                        "notes": "Compliant",
                    }
                ],
                "recommended_vendor": "Vendor A",
                "recommendation_rationale": "Compliant",
                "findings": [
                    {
                        "id": "BID-001",
                        "category": "Pricing",
                        "status": "recommended",
                        "summary": "Vendor A bid $410,000.",
                        "confidence": 0.95,
                        "sources": [
                            {"document": "bid_a.md", "location": "L3", "excerpt": "Price: $410,000"}
                        ],
                    }
                ],
            }
        )
    )
    bid_res = run_bid_leveling(
        str(spec),
        [str(bid_a)],
        compliance_result=comp_res,
        client=bid_client,
        logger=logger,
    )
    assert "REQ-001" in bid_client.captured_calls[0]["messages"][1]["content"]

    sch_client = RawResponseClient(
        json.dumps(
            {
                "overall_risk_level": "low",
                "critical_items": [
                    {
                        "rank": 1,
                        "item": "Switchgear",
                        "vendor": "Vendor A",
                        "lead_time_weeks": 16,
                        "risk_level": "low",
                        "mitigation": "Track milestones.",
                    }
                ],
                "findings": [
                    {
                        "id": "SCH-001",
                        "category": "Lead Time",
                        "status": "low_risk",
                        "summary": "Vendor A delivers in 16 weeks vs 18 weeks target.",
                        "confidence": 0.95,
                        "sources": [
                            {"document": "bid_a.md", "location": "L4", "excerpt": "Delivery: 16 weeks ARO"}
                        ],
                    }
                ],
            }
        )
    )
    sch_res = run_schedule_risk(
        str(spec),
        [str(bid_a)],
        target_on_site_weeks=18,
        bid_leveling_result=bid_res,
        client=sch_client,
        logger=logger,
    )
    assert "BID-001" in sch_client.captured_calls[0]["messages"][1]["content"]
    assert sch_res.review_status == "approved"

    # First specialist also accepts prior_result
    comp2_client = RawResponseClient(comp_client.raw_content)
    run_compliance_check(str(spec), str(bid_a), prior_result=sch_res, client=comp2_client, logger=logger)
    assert "SCH-001" in comp2_client.captured_calls[0]["messages"][1]["content"]


def test_failure_handling_pdf_empty_timeout_and_invalid_json(tmp_path: Path) -> None:
    """Malformed PDF, empty doc, LLM timeout, and invalid JSON return needs_human_review."""
    valid_spec = tmp_path / "spec.md"
    valid_spec.write_text("# Spec\n- 480V\n", encoding="utf-8")
    valid_bid = tmp_path / "bid.md"
    valid_bid.write_text("# Bid\n- 480V\n", encoding="utf-8")
    logger = RunLogger(log_path=tmp_path / "runs.jsonl")

    # 1. Malformed PDF
    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\xff\xfe\x00corrupt")
    for res in (
        run_compliance_check(str(bad_pdf), str(valid_bid), logger=logger),
        run_bid_leveling(str(valid_spec), [str(bad_pdf)], logger=logger),
        run_schedule_risk(str(valid_spec), [str(bad_pdf)], logger=logger),
    ):
        assert res.review_status == "needs_human_review"
        assert res.confidence == 0.0
        assert res.data.error

    # 2. Empty document
    empty_doc = tmp_path / "empty.md"
    empty_doc.write_text("   \n  ", encoding="utf-8")
    for res in (
        run_compliance_check(str(empty_doc), str(valid_bid), logger=logger),
        run_bid_leveling(str(valid_spec), [str(empty_doc)], logger=logger),
        run_schedule_risk(str(valid_spec), [str(empty_doc)], logger=logger),
    ):
        assert res.review_status == "needs_human_review"
        assert res.confidence == 0.0
        assert res.data.error and "empty" in res.data.error.lower()

    # 3. LLM timeout
    timeout_client = RawResponseClient(exc=httpx.ReadTimeout("timed out"))
    for res in (
        run_compliance_check(str(valid_spec), str(valid_bid), client=timeout_client, logger=logger),
        run_bid_leveling(str(valid_spec), [str(valid_bid)], client=timeout_client, logger=logger),
        run_schedule_risk(str(valid_spec), [str(valid_bid)], client=timeout_client, logger=logger),
    ):
        assert res.review_status == "needs_human_review"
        assert res.confidence == 0.0
        assert res.data.error and "timed out" in res.data.error.lower()

    # 4. Invalid JSON (syntax error and non-object JSON like [])
    for bad_raw in ("{not valid json", "[]"):
        bad_json_client = RawResponseClient(raw_content=bad_raw)
        for res in (
            run_compliance_check(str(valid_spec), str(valid_bid), client=bad_json_client, logger=logger),
            run_bid_leveling(str(valid_spec), [str(valid_bid)], client=bad_json_client, logger=logger),
            run_schedule_risk(str(valid_spec), [str(valid_bid)], client=bad_json_client, logger=logger),
        ):
            assert res.review_status == "needs_human_review"
            assert res.confidence == 0.0
            assert res.data.error
